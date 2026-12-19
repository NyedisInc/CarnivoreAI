
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from typing import FrozenSet, Optional

from src.core import db

UPPER_RANKS = ("alpha", "company", "project")
SEAT = "seat"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Lead:

    rank: Optional[str]
    agent_id: Optional[int] = None
    project_id: Optional[int] = None
    session_row_id: Optional[int] = None
    turn_authority: str = "none"
    scope: FrozenSet[int] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Target:

    session_row_id: Optional[int]
    project_id: Optional[int]
    swarm_agent_id: Optional[int]
    rank: Optional[str] = None


def _path() -> Optional[str]:
    from src.config import settings

    path = db.db_path_for(settings.get_state_dir())
    return path if os.path.exists(path) else None


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _descendants(conn: sqlite3.Connection, agent_id: int) -> FrozenSet[int]:
    rows = conn.execute(
        "WITH RECURSIVE tree(id) AS (SELECT ? UNION SELECT a.id FROM swarm_agents a JOIN tree t ON a.parent_id = t.id "
        "WHERE a.torn_down_at IS NULL) SELECT a.session_row_id FROM swarm_agents a JOIN tree t ON a.id = t.id "
        "WHERE a.session_row_id IS NOT NULL", (agent_id,)).fetchall()
    return frozenset(int(r[0]) for r in rows)


def resolve_pane(tmux_name: str, session_ids: tuple) -> Lead:
    path = _path()
    if path is None:
        return Lead(None)
    ids = tuple(i for i in session_ids if i) or ("",)
    marks = ",".join("?" for _ in ids)
    match = f"(s.tmux_name = ? OR s.legacy_session_id IN ({marks}))"
    try:
        with closing(db.connect(path, create=False)) as conn:
            row = conn.execute(
                f"SELECT a.id, a.rank, a.project_id, a.turn_authority, s.id FROM swarm_agents a JOIN sessions s ON s.id = a.session_row_id "
                f"WHERE a.torn_down_at IS NULL AND a.rank IN ('alpha','company','project') AND {match} "
                "ORDER BY CASE a.rank WHEN 'alpha' THEN 0 WHEN 'company' THEN 1 ELSE 2 END LIMIT 1", (tmux_name, *ids)).fetchone()
            if row is not None:
                scope = _descendants(conn, int(row[0])) if row[1] != "project" else frozenset()
                return Lead(row[1], int(row[0]), row[2], int(row[4]), row[3] or "none", scope)
            if not _has_table(conn, "work_project_roles"):
                return Lead(None)
            seat = conn.execute(
                f"SELECT r.list_key, s.id FROM work_project_roles r JOIN sessions s "
                f"ON (s.session_uuid = r.lead_key OR s.legacy_session_id = r.lead_key) "
                f"WHERE r.lead_by = 'pinned' AND r.lead_key <> '' AND {match} LIMIT 1", (tmux_name, *ids)).fetchone()
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError):
        return Lead(UNKNOWN)
    if seat is None:
        return Lead(None)
    return Lead(SEAT, None, int(seat[0]) if str(seat[0]).isdigit() else None, int(seat[1]))


def resolve_proxied(agent_id: int) -> Lead:
    path = _path()
    if path is None:
        return Lead(None)
    try:
        with closing(db.connect(path, create=False)) as conn:
            row = conn.execute("SELECT rank, project_id FROM swarm_agents WHERE id = ? AND torn_down_at IS NULL", (agent_id,)).fetchone()
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError):
        return Lead(UNKNOWN)
    if row is None or row[0] not in UPPER_RANKS:
        return Lead(None)
    return Lead(UNKNOWN, agent_id, row[1])


def target_by_row(session_row_id: Optional[int] = None, session_uuid: Optional[str] = None) -> Optional[Target]:
    path = _path()
    if path is None:
        return None
    where, value = ("s.id = ?", session_row_id) if session_row_id is not None else ("s.session_uuid = ?", session_uuid)
    with closing(db.connect(path, create=False)) as conn:
        row = conn.execute(
            f"SELECT s.id, s.project_id, a.id, a.rank FROM sessions s LEFT JOIN swarm_agents a "
            f"ON a.session_row_id = s.id AND a.torn_down_at IS NULL WHERE {where}", (value,)).fetchone()
    return None if row is None else Target(int(row[0]), row[1], row[2], row[3])


def seat_project(session_row_id: int) -> Optional[int]:
    path = _path()
    if path is None:
        return None
    with closing(db.connect(path, create=False)) as conn:
        if not _has_table(conn, "work_project_roles"):
            return None
        row = conn.execute(
            "SELECT r.list_key FROM work_project_roles r JOIN sessions s ON (s.session_uuid = r.lead_key OR s.legacy_session_id = r.lead_key) "
            "WHERE r.lead_by = 'pinned' AND r.lead_key <> '' AND s.id = ? LIMIT 1", (session_row_id,)).fetchone()
    return int(row[0]) if row is not None and str(row[0]).isdigit() else None
