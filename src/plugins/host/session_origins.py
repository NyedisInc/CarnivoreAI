
from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import FrozenSet

import structlog

from src.plugins.sdk.session_origins import SessionOriginsUnreadable

logger = structlog.get_logger()

AGENT_MADE_SUBQUERY = (
    "SELECT session_uuid AS uuid, created_title FROM session_creators "
    "UNION ALL SELECT child_uuid, created_title FROM agent_spawn_links WHERE child_uuid IS NOT NULL AND parent_kind = 'session'"
)
QUERY = (
    f"SELECT s.session_uuid FROM sessions s JOIN ({AGENT_MADE_SUBQUERY}) c ON c.uuid = s.session_uuid "
    "WHERE s.session_uuid IS NOT NULL AND ((s.title IS NULL OR TRIM(s.title) = '') OR (c.created_title IS NOT NULL AND s.title = c.created_title))"
)


def agent_made_from(conn: sqlite3.Connection) -> FrozenSet[str]:
    try:
        return frozenset(str(r[0]) for r in conn.execute(f"SELECT DISTINCT uuid FROM ({AGENT_MADE_SUBQUERY})").fetchall() if r[0])
    except sqlite3.Error as exc:
        raise SessionOriginsUnreadable(type(exc).__name__) from exc


def unnamed_from(conn: sqlite3.Connection) -> FrozenSet[str]:
    try:
        return frozenset(str(r[0]) for r in conn.execute(QUERY).fetchall())
    except sqlite3.Error as exc:
        raise SessionOriginsUnreadable(type(exc).__name__) from exc


def unnamed_agent_made() -> FrozenSet[str]:
    from src.config import settings  # noqa: PLC0415
    from src.core.db import DatastoreError, db_path_for  # noqa: PLC0415
    from src.core.db_reuse.core_read import lend_pooled_or_raise  # noqa: PLC0415

    try:
        with closing(lend_pooled_or_raise(db_path_for(settings.get_state_dir()))) as conn:
            return unnamed_from(conn)
    except (sqlite3.Error, DatastoreError) as exc:
        logger.warning("cplug_session_origins_unreadable", error_type=type(exc).__name__, error=str(exc)[:200])
        raise SessionOriginsUnreadable(type(exc).__name__) from exc
