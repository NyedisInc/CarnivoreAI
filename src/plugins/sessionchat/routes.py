
from __future__ import annotations

import asyncio
from typing import Annotated, Any, Dict, FrozenSet, List, NoReturn, Optional

from fastapi import Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from src.plugins.sdk import CplugContext, cplug_context, cplug_router
from src.plugins.sdk.session_chat import DEFAULT_ROW_LIMIT, MAX_ROW_LIMIT, ChatRefused, ChatService, LiveHost, TimelineFeed, public_row
from src.plugins.sessionchat.store import ChatStore

router = cplug_router("sessionchat")

MAX_TEXT_CHARS: int = 100_000
TOPIC: str = "rows"
APP_ATTR: str = "sessionchat_service"
LOCK_ATTR: str = "sessionchat_service_lock"
NOT_FOUND_CODES: FrozenSet[str] = frozenset({"session_not_found", "row_not_found"})
UNPROCESSABLE_CODES: FrozenSet[str] = frozenset({"command_not_supported", "client_id_invalid", "key_unknown"})
UNAVAILABLE_CODES: FrozenSet[str] = frozenset({"session_starting"})
BODY_PREFIX: str = "body_"
DETAIL_KEY_PREFIX: str = "api.error."


class SendBody(BaseModel):
    """The body of a send. Fields: text (str) - the message, 1 to :data:`MAX_TEXT_CHARS` characters; client_id (str | None) - the client's id for
    this one message, checked by the service (a bad one is ``422 client_id_invalid`` in the usual ``{code, detail}`` shape)."""

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    client_id: Optional[str] = Field(default=None)


class KeyBody(BaseModel):
    """The body of a key press. Fields: key (str) - a name of the key bar (``ENTER``); the service refuses a name it does not know with ``422 key_unknown``."""

    key: str = Field(min_length=1, max_length=32)


def status_of(code: str) -> int:
    if code in NOT_FOUND_CODES:
        return 404
    if code in UNAVAILABLE_CODES:
        return 503
    if code in UNPROCESSABLE_CODES or code.startswith(BODY_PREFIX):
        return 422
    return 409


def _refuse(exc: ChatRefused) -> NoReturn:
    raise HTTPException(status_code=status_of(exc.code), detail={"code": exc.code, "detail": DETAIL_KEY_PREFIX + exc.code}) from exc


async def ensure_service(app: Any, ctx: CplugContext) -> ChatService:
    state = app.state
    async with _start_lock(state):
        service = getattr(state, APP_ATTR, None)
        if service is None:
            service = ChatService(ChatStore(ctx.storage), TimelineFeed(), LiveHost(app), lambda uuid: ctx.notify(TOPIC, uuid))
            await service.start()
            setattr(state, APP_ATTR, service)
    return service


async def ensure_service_on_start(app: Any, ctx: CplugContext) -> None:
    existing = getattr(app.state, APP_ATTR, None)
    if existing is not None:
        await existing.resume()
        return
    await ensure_service(app, ctx)


async def ensure_service_on_stop(app: Any, ctx: CplugContext) -> None:
    existing = getattr(app.state, APP_ATTR, None)
    if existing is not None:
        await existing.host_stopped()


async def service_for(request: Request, ctx: CplugContext) -> ChatService:
    return await ensure_service(request.app, ctx)


def _start_lock(state: Any) -> asyncio.Lock:
    lock = getattr(state, LOCK_ATTR, None)
    if lock is None:
        lock = asyncio.Lock()
        setattr(state, LOCK_ATTR, lock)
    return lock


@router.get("/sessions/{session}/rows")
async def list_rows(request: Request, session: str, limit: Annotated[int, Query(ge=1, le=MAX_ROW_LIMIT)] = DEFAULT_ROW_LIMIT,
                    peek: bool = False, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, List[Dict[str, Any]]]:
    """The session's newest chat rows from the store (a receipt pass is scheduled, not run here; a row that moves is pushed).

    Inputs: request; session (``ses_`` id, tmux name, ``adopted:`` id or session uuid); limit (newest rows to return, default :data:`DEFAULT_ROW_LIMIT`);
    peek (True: ONLY read, schedule no pass and no drain, so looking at an asleep session's waiting messages from its Sessions page panel can never wake it).
    Output: ``{rows: [...]}`` in send order. Example: GET /api/v1/cplugs/sessionchat/sessions/ses_1/rows?limit=50 -> {"rows": [{"id": "cr_..", ...}]}
    """
    try:
        return {"rows": [public_row(r) for r in await (await service_for(request, ctx)).rows(session, limit, kick=not peek)]}
    except ChatRefused as exc:
        _refuse(exc)


@router.post("/sessions/{session}/rows", status_code=201)
async def send(request: Request, session: str, body: SendBody, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, Any]:
    """Queue one message for the session; the drain pastes it when the pane can take it. Inputs: request; session; body. Output: the row."""
    try:
        return public_row(await (await service_for(request, ctx)).send(session, body.text, body.client_id))
    except ChatRefused as exc:
        _refuse(exc)


@router.post("/sessions/{session}/keys")
async def press_key(request: Request, session: str, body: KeyBody, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, Any]:
    """Press one named key of the chat's key bar in the session, refused while a dialog is open or the pane cannot be read. Inputs: request; session; body. Output: ``{sent: true}``."""
    try:
        return await (await service_for(request, ctx)).press_key(session, body.key)
    except ChatRefused as exc:
        _refuse(exc)


@router.post("/rows/{row}/leave-it")
async def leave_it(request: Request, row: str, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, Any]:
    """Leave an uncertain message alone. Inputs: request; row (the row id). Output: the row. 409 not_uncertain, 404 row_not_found."""
    try:
        return public_row(await (await service_for(request, ctx)).leave_it(row))
    except ChatRefused as exc:
        _refuse(exc)


@router.post("/rows/{row}/send-it")
async def send_it(request: Request, row: str, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, Any]:
    """Finish a stopped send, only when the transcript still shows no record. Inputs: request; row. Output: the row."""
    try:
        return public_row(await (await service_for(request, ctx)).send_it(row))
    except ChatRefused as exc:
        _refuse(exc)


@router.post("/rows/{row}/send-again", status_code=201)
async def send_again(request: Request, row: str, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, Any]:
    """Send an uncertain or failed message again as a NEW row. Inputs: request; row. Output: the new row."""
    try:
        return public_row(await (await service_for(request, ctx)).send_again(row))
    except ChatRefused as exc:
        _refuse(exc)


@router.post("/rows/{row}/send-now")
async def send_now(request: Request, row: str, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, Any]:
    """Send a waiting message now (its wait clock starts again). Inputs: request; row. Output: the row. 409 row_dropped / not_waiting, 404 row_not_found."""
    try:
        return public_row(await (await service_for(request, ctx)).send_now(row))
    except ChatRefused as exc:
        _refuse(exc)


@router.post("/rows/{row}/drop")
async def drop(request: Request, row: str, ctx: CplugContext = Depends(cplug_context("sessionchat"))) -> Dict[str, Any]:
    """Drop a waiting message: it is never sent. Inputs: request; row. Output: the row (its text included). 409 being_sent / not_waiting, 404 row_not_found."""
    try:
        return public_row(await (await service_for(request, ctx)).drop(row))
    except ChatRefused as exc:
        _refuse(exc)
