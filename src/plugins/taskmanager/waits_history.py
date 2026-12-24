
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List

from src.plugins.taskmanager import blockers

WAIT_COLUMNS = ("id", "kind", "waiting_on", "status", "set_by", "set_at", "expect_by", "deadline", "ended_at", "ended_note")


def waits_of(conn: sqlite3.Connection, item_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute(f"SELECT {', '.join(WAIT_COLUMNS)} FROM work_item_waits WHERE item_id = ? AND legacy = 0 ORDER BY id DESC", (item_id,)).fetchall()
    return [{name: row[name] for name in WAIT_COLUMNS} for row in rows]


def blockers_of(conn: sqlite3.Connection, item_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute("SELECT * FROM work_blockers WHERE item_id = ? ORDER BY id DESC", (item_id,)).fetchall()
    return [blockers.entry_dict(row) for row in rows]


def history_of(conn: sqlite3.Connection, item_id: int) -> Dict[str, Any]:
    return {"item": item_id, "waits": waits_of(conn, item_id), "blockers": blockers_of(conn, item_id)}
