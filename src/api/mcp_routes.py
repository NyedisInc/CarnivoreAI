
from __future__ import annotations

import hashlib

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from slowapi.util import get_remote_address

from src.api.agent_auth import SESSION_HEADER, require_agent
from src.api.auth import limiter
from src.api.request_log import LOG_EXTRA_KEY
from src.config import settings
from src.core.mcp import channel as channel_events
from src.core.mcp import channel_launch_probe as launch_probe
from src.core.mcp import call_budget, protocol, token_store
from src.core.mcp.attachment_probe import store as probe_store
from src.core.mcp.caller import AgentCaller
from src.plugins.host import mcp as cplug_mcp

logger = structlog.get_logger()
router = APIRouter()

CLIENT_CLOSED_STATUS = 499


def mcp_enabled() -> None:
    try:
        enabled = settings.load_auth_config().mcp.enabled
    except (ValueError, OSError) as exc:
        logger.warning("mcp_config_unreadable", error=str(exc))
        enabled = False
    if not enabled:
        raise HTTPException(status_code=404, detail="Not Found")


def _rate_key(request: Request) -> str:
    verified_id = getattr(getattr(request, "state", None), "mcp_caller_id", None)
    if isinstance(verified_id, str) and verified_id:
        return "agent:" + hashlib.sha256(verified_id.encode("utf-8")).hexdigest()[:16]
    return get_remote_address(request)


async def _authenticated_agent(
    request: Request, caller: AgentCaller = Depends(require_agent)
) -> AgentCaller:
    caller_id = getattr(caller, "current_session_id", None)
    if isinstance(caller_id, str) and caller_id:
        request.state.mcp_caller_id = caller_id
    return caller


@router.post("/mcp", dependencies=[Depends(mcp_enabled)])
@limiter.limit("600/minute", key_func=_rate_key)
async def mcp_post(
    request: Request, caller: AgentCaller = Depends(_authenticated_agent)
) -> Response:
    """Handle one JSON-RPC message or batch from an authenticated agent.

    Inputs: request (Request); caller (AgentCaller) - from ``require_agent``.
    Output: JSON reply, or 202 with no body for notifications, 499 when the client hung up mid-body (nobody reads it), 413 when the
      body is over the cap (``protocol.MAX_BODY_BYTES``, or a larger one only for one call of a tool that takes files inline,
      ``protocol.body_allowed``; nothing past ``protocol.max_read_bytes()`` is ever read).
    """
    too_large = JSONResponse({"error": "request too large"}, status_code=413)
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > protocol.max_read_bytes():
        return too_large
    chunks: list[bytes] = []
    size = 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > protocol.max_read_bytes():
                return too_large
            chunks.append(chunk)
    except ClientDisconnect:
        logger.debug("mcp_client_disconnected", route=request.url.path, client=get_remote_address(request), bytes_read=size)
        return Response(status_code=CLIENT_CLOSED_STATUS)
    raw = b"".join(chunks)
    if not protocol.body_allowed(raw, caller):
        return too_large
    request.scope[LOG_EXTRA_KEY] = {"rpc": protocol.rpc_methods(raw)}
    proto = "https" if request.headers.get("x-forwarded-proto") == "https" else request.url.scheme
    await cplug_mcp.boot_judged()
    with call_budget.using(call_budget.from_header(request.headers.get(call_budget.HEADER))), \
            probe_store.using_origin(request.headers.get("host", ""), proto):
        status, payload, headers = await protocol.handle_body(
            raw, request.app.state.session_manager, caller, request.app, channel=_channel_caller(request, caller),
            session_id=request.headers.get(protocol.SESSION_ID_HEADER),
        )
    if payload is None:
        return Response(status_code=status, headers=headers)
    return JSONResponse(payload, status_code=status, headers=headers)


def _channel_caller(request: Request, caller: AgentCaller) -> bool:
    return (not caller.external and channel_events.channel_requested(request.headers)
            and channel_events.channels_enabled())


@router.get("/mcp", dependencies=[Depends(mcp_enabled)])
async def mcp_stream(request: Request) -> Response:
    """The Claude Code channel stream for a channel launch; 405 for everyone else, as before.

    Description: authenticated like ``POST /mcp`` (the pane's hook token) but only AFTER the cheap header and setting
      checks, so a non-channel client still gets the silent 405 it always got. The stream is registered under the
      token's tmux name and carries ``notifications/claude/channel`` events (``channel.REGISTRY.push``).
    Inputs: request (Request). Output: an SSE stream, or 405 with ``Allow: POST``.
    Raises: HTTPException 401 or 403 from ``require_agent`` for a channel request with a bad credential.
    """
    if not (channel_events.channel_requested(request.headers) and channel_events.channels_enabled()):
        return Response(status_code=405, headers={"Allow": "POST"})
    caller = await require_agent(request)
    if caller.external:
        return Response(status_code=405, headers={"Allow": "POST"})
    await cplug_mcp.boot_judged()
    body = channel_events.stream_events(caller.tmux_name, caller.current_session_id,
                                        fingerprint=lambda: protocol.tool_fingerprint(caller, True),
                                        plugin=channel_events.plugin_requested(request.headers),
                                        launch=channel_events.launch_declared(request.headers),
                                        resolve=lambda: launch_probe.launch_from_pane(
                                            caller.tmux_name, request.app.state.session_manager.tmux_socket_name()))
    return StreamingResponse(body, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


@router.delete("/mcp", dependencies=[Depends(mcp_enabled)])
async def mcp_no_teardown() -> Response:
    """No session teardown (the server keeps no MCP session state): 405, POST only.

    Output: Response 405 with ``Allow: POST``.
    """
    return Response(status_code=405, headers={"Allow": "POST"})
