
from __future__ import annotations

import asyncio
import json
import secrets
from contextlib import aclosing
from typing import Any, AsyncIterator, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from src.api.auth import limiter
from src.api.capped_reads import read_capped_body
from src.api.mcp_routes import CLIENT_CLOSED_STATUS, _authenticated_agent, _rate_key, mcp_enabled
from src.config import settings
from src.core.mcp.caller import AgentCaller
from src.core.mcp.protocol import INVALID_REQUEST, PARSE_ERROR, SESSION_ID_HEADER, _error, _result
from src.core.shared_helpers.launch_file import shared_entry
from src.core.shared_helpers.pool import HELPERS
from src.core.shared_helpers.process import HELPER_ERROR, HelperError

router = APIRouter()

MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_LABEL = 128


def _entry(name: str) -> Mapping[str, Any]:
    try:
        marked = settings.load_auth_config().mcp.shared_helpers
    except (ValueError, OSError):
        marked = []
    entry = shared_entry(name, marked)
    if entry is None:
        raise HTTPException(status_code=404, detail="this helper is not shared; restart the agent to get its own copy")
    return entry


async def _pane(caller: AgentCaller = Depends(_authenticated_agent)) -> AgentCaller:
    if caller.from_token or caller.proxied_agent_id:
        raise HTTPException(status_code=403, detail="only an agent on this computer may use a shared helper")
    return caller


async def _events(name: str, entry: Mapping[str, Any], owner: str, message: Mapping[str, Any]) -> AsyncIterator[str]:
    yield ": started\n\n"
    try:
        async with aclosing(HELPERS.request(name, entry, owner, message)) as answers:
            async for answer in answers:
                yield ": waiting\n\n" if answer is None else f"event: message\ndata: {json.dumps(answer)}\n\n"
    except HelperError as exc:
        yield f"event: message\ndata: {json.dumps(_error(message['id'], HELPER_ERROR, str(exc)))}\n\n"


@router.post("/mcp/shared/{name}", dependencies=[Depends(mcp_enabled)])
@limiter.limit("600/minute", key_func=_rate_key)
async def shared_helper_post(request: Request, name: str, caller: AgentCaller = Depends(_pane)) -> Response:
    """Handle one JSON-RPC message of one agent for one shared helper.

    Inputs: request (Request); name (str) - the helper's name in the owner's file; caller (AgentCaller).
    Output: JSON for ``initialize`` and ``ping``, an event stream for a request, 202 with no body for a notification,
      400 for a body that is not one JSON-RPC message, 404 for a name that is not shared, 413 over the size cap.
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
            HELPERS.cancel(name, owner, params.get("requestId"), params.get("reason"))
        return Response(status_code=202)
    if method == "ping":
        return JSONResponse(_result(message["id"], {}))
    entry = await asyncio.to_thread(_entry, name)
    if method == "initialize":
        try:
            result = await HELPERS.connect(name, entry)
        except HelperError as exc:
            return JSONResponse(_error(message["id"], HELPER_ERROR, str(exc)))
        return JSONResponse(_result(message["id"], result), headers={SESSION_ID_HEADER: secrets.token_hex(16)})
    return StreamingResponse(_events(name, entry, owner, message), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


@router.api_route("/mcp/shared/{name}", methods=["GET", "DELETE"], dependencies=[Depends(mcp_enabled)])
async def shared_helper_post_only(name: str) -> Response:
    """No push stream and no session to end: 405, which a client takes as "not offered". Output: Response 405."""
    return Response(status_code=405, headers={"Allow": "POST"})
