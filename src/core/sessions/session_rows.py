
from __future__ import annotations

import sqlite3
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Sequence

from src.core.db_reuse.one_step import fetch_rows, table_columns

ROW_STATE_COLUMNS = (
    "archived_at", "lifecycle", "lifecycle_source", "claude_session_uuid", "agent_family", "agent_type",
    "tmux_socket", "tmux_name", "tmux_created_epoch", "launch_record", "working_dir", "parent_session_id",
)

RECORD_COLUMNS = ROW_STATE_COLUMNS + (
    "id", "session_uuid", "origin", "adopted_at", "lifecycle_checked_at", "project_id", "project_attribution",
    "agent_family_source", "model", "title", "fork_kind", "created_at", "last_seen_running_at", "last_work_at",
    "notifications_muted", "agent_managed", "notification_policy_generation", "host_key", "kind",
)


class UnreadColumnError(RuntimeError):
    pass


class NarrowRow(dict):

    __slots__ = ("_unread",)

    def __init__(self, data: Any, unread: FrozenSet[str]) -> None:
        super().__init__(data)
        self._unread = unread

    def _refuse(self, key: object) -> None:
        if key in self._unread and not dict.__contains__(self, key):
            raise UnreadColumnError(f"sessions.{key} was not selected: add it to this read's columns")

    def __missing__(self, key: str) -> Any:
        self._refuse(key)
        raise KeyError(key)

    def __contains__(self, key: object) -> bool:
        self._refuse(key)
        return dict.__contains__(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        self._refuse(key)
        return dict.get(self, key, default)

    def copy(self) -> "NarrowRow":
        return NarrowRow(self, self._unread)


def select_sessions(
    conn: sqlite3.Connection, columns: Optional[Iterable[str]], clauses: Sequence[str], values: Sequence[Any],
    *, project_join: bool,
) -> List[Dict[str, Any]]:
    present, unread = table_columns(conn, "sessions"), frozenset()
    if columns is not None:
        wanted = set(columns)
        unread = frozenset(present) - wanted
        present = [name for name in present if name in wanted]
    selected = ", ".join(f"s.{name}" for name in present) or "s.*"
    if project_join:
        query = f"SELECT {selected}, p.display_name AS project_name FROM sessions s LEFT JOIN projects p ON p.id = s.project_id"
    else:
        query = f"SELECT {selected}, NULL AS project_name FROM sessions s"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    names = (*present, "project_name")
    rows = fetch_rows(conn, query + " ORDER BY s.id DESC", values, names)
    if columns is None:
        return [dict(zip(names, row)) for row in rows]
    return [NarrowRow(zip(names, row), unread) for row in rows]
