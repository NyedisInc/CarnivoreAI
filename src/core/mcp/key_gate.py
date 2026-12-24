
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Mapping, Optional

import structlog

from src.core.approvals import dialog_gate
from src.core.approvals.agent_answer_scope import held_reason
from src.core.approvals.extract import ROLE_OPTION, Dialog, extract_dialog
from src.core.db import DatastoreError
from src.core.hosts.ddl import HOST_STATE_UP
from src.core.mcp import federated
from src.core.mcp.common import ToolError
from src.core.session_status import STATUS_UNKNOWN

logger = structlog.get_logger()

_LONE_ENTER = b"\r"
_READ_ERRORS = (OSError, RuntimeError, ValueError, AttributeError)
_PEER_READ_ERRORS = (*_READ_ERRORS, ToolError, DatastoreError, sqlite3.Error)

CHANGED = ("nothing was sent: what the pane shows changed since this was decided, or it can no longer be read (a dialog may "
           "have opened). read it with session_dialog_get and answer it with session_dialog_answer")


@dataclass(frozen=True)
class Pane:

    open: bool = False
    fingerprint: str = ""
    beast_ok: bool = False


async def _decoded(app: Any, info: Any) -> Optional[Dialog]:
    try:
        text = await dialog_gate._default_capture(app.state.session_manager, str(info.tmux_session))
    except _READ_ERRORS as exc:
        logger.warning("mcp_key_gate_pane_unread", session_id=info.session.id, error_type=type(exc).__name__)
        return None
    return extract_dialog(text, info.agent_family) if text else None


def _beast_ok(shown: Any, data: bytes) -> bool:
    if not isinstance(shown, Mapping) or data != _LONE_ENTER:
        return False
    rows, cursor = shown.get("rows"), shown.get("cursor")
    if not isinstance(rows, list) or type(cursor) is not int or not 0 <= cursor < len(rows):
        return False
    row = rows[cursor]
    if not isinstance(row, Mapping) or row.get("role") != ROLE_OPTION:
        return False
    return held_reason(shown, {"option": row.get("label")}) is None


def _pane(verdict: str, shown: Any, data: bytes) -> Pane:
    if verdict == dialog_gate.CLEAR and shown is None:
        return Pane()
    fingerprint = str(shown.get("fingerprint") or "") if isinstance(shown, Mapping) else ""
    return Pane(True, fingerprint, verdict == dialog_gate.OPEN and _beast_ok(shown, data))


async def read_pane(app: Any, info: Any) -> tuple[str, Optional[dict]]:
    try:
        verdict = await dialog_gate.dialog_verdict(app.state, info.session.id)
    except _READ_ERRORS as exc:
        logger.warning("mcp_key_gate_unread", session_id=info.session.id, error_type=type(exc).__name__)
        verdict = dialog_gate.UNREADABLE
    dialog = None if verdict == dialog_gate.CLEAR else await _decoded(app, info)
    return verdict, dialog.to_dict() if dialog else None


async def _look_peer(info: Any, data: bytes) -> Pane:
    from src.core.mcp import dialog_tools

    if info.host_state != HOST_STATE_UP:
        return Pane(True)
    try:
        answer = await dialog_tools.peer_dialog(info, fresh=True)
    except _PEER_READ_ERRORS as exc:
        logger.warning("mcp_key_gate_peer_unread", session_id=info.session.id, error=str(exc)[:200])
        return Pane(True)
    verdict, shown = answer.get("pane"), answer["dialog"]
    if verdict is None:
        unmeasured = info.activity_status == STATUS_UNKNOWN and (info.agent_family is None or dialog_gate.is_agent_pane(info))
        verdict = dialog_gate.OPEN if shown is not None or unmeasured or dialog_gate.row_waits(info) else dialog_gate.CLEAR
    return _pane(verdict, shown, data)


async def look(app: Any, info: Any, data: bytes = b"") -> Pane:
    if federated.is_remote(info):
        return await _look_peer(info, data)
    return _pane(*await read_pane(app, info), data)


async def require(app: Any, info: Any, seen: Pane) -> None:
    now = await look(app, info)
    if (now.open, now.fingerprint) != (seen.open, seen.fingerprint):
        raise ToolError(CHANGED)
