
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional, Tuple

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request

from src.api.auth import require_auth
from src.api.error_response import api_error
from src.api.parked_work_listing import dormant_wire, stuck_view_for, stuck_wire
from src.api.peer_auth import require_peer_sessions
from src.api.remote_route_guard import refuse_remote
from src.core.stuck import allow_store, expected
from src.core.stuck.allow import AllowListError
from src.core.stuck.expected import StuckSplit
from src.core.stuck.expected_store import ExpectedStoreError
from src.models.stuck import SessionStuck, StuckAllow, StuckExpectedRequest

logger = structlog.get_logger()
router = APIRouter()


def _state_of(view: Optional[StuckSplit]) -> SessionStuck:
    if view is None:
        return SessionStuck(measured=False)
    return SessionStuck(measured=True, items=stuck_wire(view.active),
                       expected=stuck_wire(view.expected) + dormant_wire(view.dormant))


async def _session_view(request: Request, session_id: str, action: str) -> Tuple[Any, Optional[StuckSplit]]:
    manager = request.app.state.session_manager
    refuse_remote(manager, session_id, action)
    info = await manager.get_session_info(session_id)
    if info is None:
        raise HTTPException(status_code=404, detail=f"No session with id {session_id!r}")
    return info, stuck_view_for(getattr(manager, "_attention_watcher", None), info, datetime.now(timezone.utc))


def _wake_listing(request: Request) -> None:
    publisher = getattr(request.app.state, "listing_publisher", None)
    if publisher is not None:
        publisher.wake()


def _keyed_session(info: Any, view: Optional[StuckSplit], *, needs_read: bool = True) -> str:
    uuid = getattr(info, "session_uuid", None)
    if not uuid or (view is not None and not view.keyed):
        raise HTTPException(status_code=409, detail="This session has no saved record, so a mark cannot be kept for it.")
    if needs_read and view is not None and not view.readable:
        raise HTTPException(status_code=503, detail="The expected marks could not be read.")
    return uuid


def _forget_gone_sessions() -> None:
    known = expected.known_session_uuids()
    if known is not None:
        expected.prune_missing_sessions(known)


def _save_mark(uuid: str, item: Any, at: datetime) -> None:
    expected.default_store().mark(uuid, item, at)
    _forget_gone_sessions()


def _remove_mark(uuid: str, item_id: str) -> None:
    expected.default_store().unmark(uuid, item_id)
    _forget_gone_sessions()


@router.get("/sessions/{session_id}/stuck", response_model=SessionStuck, dependencies=[Depends(require_peer_sessions)])
async def get_session_stuck(request: Request, session_id: str) -> SessionStuck:
    """List what looks stuck in one session (kind, since, detail, pids, id), and separately what the owner marked expected.

    Inputs: request (Request); session_id (str). Output: SessionStuck - ``measured`` false when nothing could be measured.
    Raises: HTTPException 404 - unknown session; 409 - a remote session.
    Example: GET /api/v1/sessions/ses_abc/stuck
    """
    _info, view = await _session_view(request, session_id, "the stuck read")
    return _state_of(view)


@router.post("/sessions/{session_id}/stuck/expected", response_model=SessionStuck, dependencies=[Depends(require_auth)])
async def mark_stuck_expected(request: Request, session_id: str, body: StuckExpectedRequest) -> SessionStuck:
    """Mark one stuck item "this is expected": its mark and toast stop in THIS session only. Owner only; idempotent.

    A leftover shell, sleep loop or long shell is keyed on its full command, so the same command started again stays quiet; a sub-agent is
    keyed on its own id, a frozen pane on its unchanged screen, a silent Codex turn on its rollout and its last write, and an open tool call
    on its name and time, so each covers only this occurrence (a shell whose command could not be read is keyed on its own process).
    Inputs: request; session_id (str); body (item_id from the stuck list). Output: SessionStuck - the new state.
    Raises: HTTPException 404 - unknown session or item; 409 - a remote session or one with no saved record; 503 - marks unwritable.
    Example: POST /api/v1/sessions/ses_abc/stuck/expected {"item_id": "9f2c..."}
    """
    info, view = await _session_view(request, session_id, "marking a stuck item expected")
    uuid = _keyed_session(info, view)
    if view is None:
        raise HTTPException(status_code=404, detail="That item is not stuck now.")
    if any(item.key == body.item_id for item in view.expected):
        return _state_of(view)
    item = next((i for i in view.active if i.key == body.item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="That item is not stuck now.")
    try:
        await asyncio.to_thread(_save_mark, uuid, item, datetime.now(timezone.utc))
    except ExpectedStoreError as exc:
        raise HTTPException(status_code=503, detail="The expected mark could not be saved.") from exc
    _wake_listing(request)
    return _state_of((await _session_view(request, session_id, "the stuck read"))[1])


@router.delete("/sessions/{session_id}/stuck/expected/{item_id}", response_model=SessionStuck, dependencies=[Depends(require_auth)])
async def undo_stuck_expected(request: Request, session_id: str, item_id: str) -> SessionStuck:
    """Undo "this is expected": the mark comes back with no fresh toast. Owner only; idempotent (an id with no mark changes nothing).

    Inputs: request; session_id (str); item_id (the id the expected list gave). Output: SessionStuck - the new state.
    Raises: HTTPException 404 - unknown session; 409 - a remote session or one with no saved record; 503 - marks unwritable.
    Example: DELETE /api/v1/sessions/ses_abc/stuck/expected/9f2c...
    """
    info, view = await _session_view(request, session_id, "undoing a stuck mark")
    uuid = _keyed_session(info, view, needs_read=False)
    try:
        await asyncio.to_thread(_remove_mark, uuid, item_id)
    except ExpectedStoreError as exc:
        raise HTTPException(status_code=503, detail="The expected mark could not be removed.") from exc
    _wake_listing(request)
    return _state_of((await _session_view(request, session_id, "the stuck read"))[1])


@router.get("/stuck/allow", response_model=StuckAllow, dependencies=[Depends(require_auth)])
async def get_stuck_allow() -> StuckAllow:
    """The owner's allow list. Output: StuckAllow. Example: GET /api/v1/stuck/allow -> {"patterns": ["rsync"]}"""
    return StuckAllow(patterns=list(allow_store.configured_patterns()))


@router.put("/stuck/allow", response_model=StuckAllow, dependencies=[Depends(require_auth)])
async def put_stuck_allow(body: StuckAllow) -> StuckAllow:
    """Replace the owner's allow list (whole list, trimmed and de-duplicated).

    Inputs: body (StuckAllow). Output: StuckAllow - what was stored.
    Raises: HTTPException 400 - a bad pattern; 500 - config.json missing.
    Example: PUT /api/v1/stuck/allow {"patterns": ["rsync"]}
    """
    try:
        stored = allow_store.write_patterns(allow_store.config_path(), body.patterns)
    except AllowListError as exc:
        raise api_error(400, "invalid_request", exc) from exc
    except FileNotFoundError as exc:
        logger.error("stuck_allow_config_missing", error_type=type(exc).__name__)
        raise HTTPException(status_code=500, detail="Configuration not found.") from exc
    return StuckAllow(patterns=stored)
