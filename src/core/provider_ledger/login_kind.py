
from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import structlog

from src.core.db import column_exists, transaction
from src.core.session_identity import APP_SESSION_ID_PREFIX
from src.core.session_kind import KIND_LOGIN

if TYPE_CHECKING:
    from src.core.session_manager import SessionManager

logger = structlog.get_logger(__name__)

__all__ = ["mark_login_session", "stamp_login_session"]


def mark_login_session(conn: sqlite3.Connection, app_session_id: str) -> bool:
    if not app_session_id.startswith(APP_SESSION_ID_PREFIX):
        return False
    if not column_exists(conn, "sessions", "kind"):
        return False
    cursor = conn.execute(
        "UPDATE sessions SET kind = ? WHERE legacy_session_id = ? AND kind IS NULL",
        (KIND_LOGIN, app_session_id),
    )
    return cursor.rowcount == 1


def stamp_login_session(manager: SessionManager, app_session_id: str) -> bool:
    conn = manager._writable_datastore_connection()
    if conn is None:
        logger.warning("login_kind_no_datastore", session_id=app_session_id)
        return False
    try:
        with transaction(conn):
            return mark_login_session(conn, app_session_id)
    except sqlite3.Error as exc:
        logger.warning("login_kind_write_failed", session_id=app_session_id, error=str(exc), error_type=type(exc).__name__)
        return False
    finally:
        conn.close()
