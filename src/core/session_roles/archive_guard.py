
from __future__ import annotations

import sqlite3
from typing import Any, List, Optional, Tuple

import structlog

from src.core import session_sleep
from src.core.companion_shell.ddl import COMPANION_OF_COLUMN
from src.core.db import column_exists
from src.plugins.sdk import ports
from src.core.session_roles.read import PORT

logger = structlog.get_logger()

CODE = "last_session_lead"
ARCHIVE_PROJECT = "archive_project"
SLEEP_INSTEAD = "sleep_instead"
ARCHIVE_ANYWAY = "archive_anyway"
CHOICES = (ARCHIVE_PROJECT, SLEEP_INSTEAD, ARCHIVE_ANYWAY)
_RUNNING = "running"


def _others(conn: sqlite3.Connection, session_uuid: str) -> Tuple[Optional[int], List[str]]:
    row = conn.execute("SELECT project_id FROM sessions WHERE session_uuid = ?", (session_uuid,)).fetchone()
    if row is None or row["project_id"] is None:
        return None, []
    companion = COMPANION_OF_COLUMN if column_exists(conn, "sessions", COMPANION_OF_COLUMN) else "NULL"
    rows = conn.execute(
        f"SELECT *, {companion} AS companion FROM sessions WHERE project_id = ? AND archived_at IS NULL AND session_uuid != ? "
        "ORDER BY (last_work_at IS NULL), last_work_at DESC, updated_at DESC, id DESC", (row["project_id"], session_uuid)).fetchall()
    keep = [r["session_uuid"] for r in rows if r["companion"] is None and (r["lifecycle"] == _RUNNING or session_sleep.is_asleep(dict(r)))]
    return int(row["project_id"]), keep


def heirs(conn: sqlite3.Connection, session_uuid: str) -> List[str]:
    return _others(conn, session_uuid)[1]


def last_session(conn: sqlite3.Connection, session_uuid: str) -> Optional[Tuple[int, str]]:
    project_id, others = _others(conn, session_uuid)
    if project_id is None or others:
        return None
    named = conn.execute("SELECT display_name FROM projects WHERE id = ?", (project_id,)).fetchone()
    return (project_id, str(named["display_name"])) if named is not None else None


async def holds_lead(app_state: Any, session_uuid: str) -> bool:
    port = ports.get(PORT)
    if port is None:
        return False
    try:
        return bool(await port.holds_lead(session_uuid))
    except (OSError, RuntimeError, ValueError, LookupError, AttributeError, PermissionError) as exc:
        logger.warning("session_roles.holds_lead.failed", error=type(exc).__name__)
        return False


async def hand_over(app_state: Any, session_uuid: str, ranked: List[str]) -> Optional[str]:
    port = ports.get(PORT)
    if port is None or not ranked:
        return None
    try:
        return await port.hand_over_lead(app_state, session_uuid, ranked)
    except (OSError, RuntimeError, ValueError, LookupError, AttributeError, PermissionError) as exc:
        logger.warning("session_roles.hand_over.failed", error=type(exc).__name__)
        return None
