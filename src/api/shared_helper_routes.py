
from __future__ import annotations

import asyncio
import json
import secrets
from contextlib import aclosing
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Mapping, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from src.api.auth import limiter
from src.api.capped_reads import read_capped_body
from src.api.mcp_routes import CLIENT_CLOSED_STATUS, _authenticated_agent, _rate_key, mcp_enabled
from src.config import settings
from src.core.mcp.caller import AgentCaller
from src.core.mcp.protocol import INVALID_REQUEST, PARSE_ERROR, SESSION_ID_HEADER, _error, _result
from src.core.shared_helpers.named import Helper, find
from src.core.shared_helpers.pool import HELPERS, Agent
from src.core.shared_helpers.process import HELPER_ERROR
from src.core.shared_helpers.start import HelperError

router = APIRouter()

MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_LABEL = 128


def _helper(name: str) -> Helper:
    try:
        marked = settings.load_auth_config().mcp.shared_helpers
    except (ValueError, OSError):
        marked = []
    helper = find(name, marked)
    if helper is None:
        raise HTTPException(status_code=404, detail="Carnivore does not run this helper; restart the agent to get its own copy")
    return helper


def _agent(manager: Any, caller: AgentCaller) -> Agent:
    session_id, since = caller.current_session_id, datetime.now(timezone.utc)
    session = manager._registry.sessions.get(session_id)

    def pane() -> Optional[str]:
        watcher = manager._attention_watcher
        restarted = watcher.process_floor_for(session_id) if watcher is not None else None
        if restarted and restarted > since and not getattr(manager._registry.backends.get(session_id), "_attention_restarting", False):
            return None
        name = manager.hook_tokens.name_for(caller.session_id)
        return name if name and manager._registry.registered_ids_for_tmux_name(name) else None

    return Agent(caller.session_id, str(session.working_dir) if session is not None else None, pane)


async def _pane(caller: AgentCaller = Depends(_authenticated_agent)) -> AgentCaller:
    if caller.from_token or caller.proxied_agent_id:
        raise HTTPException(status_code=403, detail="only an agent on this computer may use a shared helper")
    return caller


def _event(message: Union[dict, bytes]) -> bytes:
    text = message if isinstance(message, bytes) else json.dumps(message).encode("ascii")
    return b"event: message\ndata: " + text + b"\n\n"


async def _events(helper: Helper, agent: Agent, owner: str, message: Mapping[str, Any]) -> AsyncIterator[bytes]:
    yield b": started\n\n"
    try:
        async with aclosing(HELPERS.request(helper, agent, owner, message)) as answers:
            async for answer in answers:
                yield b": waiting\n\n" if answer is None else _event(answer)
    except HelperError as exc:
        yield _event(_error(message["id"], HELPER_ERROR, str(exc)))


@router.post("/mcp/shared/{name}", dependencies=[Depends(mcp_enabled)])
@limiter.limit("600/minute", key_func=_rate_key)
async def shared_helper_post(request: Request, name: str, caller: AgentCaller = Depends(_pane)) -> Response:
    """Handle one JSON-RPC message of one agent for one helper.

    Inputs: request (Request); name (str) - the helper's name; caller (AgentCaller).
    Output: JSON for ``initialize`` and ``ping``, an event stream for a request, 202 with no body for a notification,
      400 for a body that is not one JSON-RPC message, 404 for a name that is not served, 413 over the size cap.
    """
    try:
        raw = await read_capped_body(request, MAX_BODY_BYTES, "message")
    except ClientDisconnect:
        return Response(status_code=CLIENT_CLOSED_STATUS)
    try:
        message = json.loads(raw)
    except ValueError:
        return JSONResponse(_error(None, PARSE_ERROR, "Parse error"), status_code=400)
    if not isinstance(message, dict) or not isinstance(message.get("method", ""), str):
        return JSONResponse(_error(None, INVALID_REQUEST, "one JSON-RPC message per request"), status_code=400)
    label = request.headers.get(SESSION_ID_HEADER, "")[:MAX_LABEL]
    owner = f"{caller.tmux_name}\n{label}"
    method: Optional[str] = message.get("method")
    if method is None or message.get("id") is None:
        params = message.get("params")
        if method == "notifications/cancelled" and isinstance(params, dict):
            HELPERS.cancel(name, caller.session_id, owner, params.get("requestId"), params.get("reason"))
        return Response(status_code=202)
    if method == "ping":
        return JSONResponse(_result(message["id"], {}))
    helper = await asyncio.to_thread(_helper, name)
    agent = _agent(request.app.state.session_manager, caller)
    if method == "initialize":
        try:
            result = await HELPERS.connect(helper, agent)
        except HelperError as exc:
            return JSONResponse(_error(message["id"], HELPER_ERROR, str(exc)))
        return JSONResponse(_result(message["id"], result), headers={SESSION_ID_HEADER: secrets.token_hex(16)})
    return StreamingResponse(_events(helper, agent, owner, message), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


@router.api_route("/mcp/shared/{name}", methods=["GET", "DELETE"], dependencies=[Depends(mcp_enabled)])
async def shared_helper_post_only(name: str) -> Response:
    """No push stream and no session to end: 405, which a client takes as "not offered". Output: Response 405."""
    return Response(status_code=405, headers={"Allow": "POST"})
