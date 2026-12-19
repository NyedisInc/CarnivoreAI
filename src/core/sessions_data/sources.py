
from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Dict, FrozenSet, Optional, Tuple

import structlog

from src.plugins.host import session_origins
from src.plugins.sdk import session_data
from src.plugins.sdk.session_origins import SessionOriginsUnreadable
from src.plugins.sdk.session_data import SaveSessionData

logger = structlog.get_logger()

def _lend() -> "closing[sqlite3.Connection]":
    from src.config import settings  # noqa: PLC0415
    from src.core.db import db_path_for  # noqa: PLC0415
    from src.core.db_reuse.core_read import lend_pooled_or_raise  # noqa: PLC0415

    return closing(lend_pooled_or_raise(db_path_for(settings.get_state_dir())))


def read_db() -> Tuple[Optional[FrozenSet[str]], Dict[int, str]]:
    from src.core.db import DatastoreError  # noqa: PLC0415

    agents: Optional[FrozenSet[str]] = None
    names: Dict[int, str] = {}
    try:
        with _lend() as conn:
            try:
                agents = session_origins.agent_made_from(conn)
            except SessionOriginsUnreadable as exc:
                logger.warning("sessions_data_creators_unreadable", error=str(exc)[:200])
            try:
                names = {int(r[0]): str(r[1] or "") for r in conn.execute("SELECT id, display_name FROM projects").fetchall()}
            except sqlite3.Error as exc:
                logger.warning("sessions_data_projects_unreadable", error_type=type(exc).__name__, error=str(exc)[:200])
    except (sqlite3.Error, DatastoreError) as exc:
        logger.warning("sessions_data_db_unreadable", error_type=type(exc).__name__, error=str(exc)[:200])
    return agents, names


def read_save() -> Tuple[Optional[SaveSessionData], Optional[str]]:
    port = session_data.get()
    if port is None:
        return None, session_data.REASON_SAVE_OFF
    reading = port.read()
    if reading.unavailable:
        return None, reading.unavailable
    return reading, None
