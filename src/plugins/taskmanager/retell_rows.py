
from __future__ import annotations

import sqlite3
from typing import Any, List, Mapping, Optional, Tuple

from src.plugins.taskmanager.rules import APPROVED_STATES, SYSTEM_AUTHOR_KEYS

PENDING, ACTED, EXHAUSTED, SUPERSEDED = "pending", "acted", "exhausted", "superseded"
SCHEDULE_S: Tuple[float, ...] = (60.0, 600.0, 3600.0, 14400.0)
MIN_GAP_S = 60.0
PASS_LIMIT = 20
_APPROVED_SQL = ",".join("?" * len(APPROVED_STATES))


def track(conn: sqlite3.Connection, item_id: int, message_id: int, created_at: float) -> None:
    conn.execute("UPDATE work_messages SET retell_mark = ?, retell_next_at = NULL WHERE item_id = ? AND retell_mark = ? AND id != ?", (SUPERSEDED, item_id, PENDING, message_id))
    conn.execute("UPDATE work_messages SET retell_mark = ?, retell_next_at = ?, retell_n = 0 WHERE id = ?", (PENDING, created_at + SCHEDULE_S[0], message_id))


def due(conn: sqlite3.Connection, now: float) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT m.id, m.item_id, m.created_at, m.retell_n, i.list_key, i.joe_seq FROM work_messages m JOIN work_items i ON i.id = m.item_id "
        f"WHERE m.retell_mark = ? AND m.retell_next_at <= ? AND i.deleted = 0 AND i.state NOT IN ({_APPROVED_SQL}) ORDER BY m.retell_next_at LIMIT ?",
        (PENDING, now, *sorted(APPROVED_STATES), PASS_LIMIT)).fetchall()


def next_due(conn: sqlite3.Connection) -> Optional[float]:
    row = conn.execute("SELECT MIN(m.retell_next_at) FROM work_messages m JOIN work_items i ON i.id = m.item_id WHERE m.retell_mark = ? AND i.deleted = 0 "
        f"AND i.state NOT IN ({_APPROVED_SQL})", (PENDING, *sorted(APPROVED_STATES))).fetchone()
    return None if row is None or row[0] is None else float(row[0])


def agent_acted(conn: sqlite3.Connection, item_id: int, message_id: int, created_at: float) -> bool:
    said = conn.execute("SELECT 1 FROM work_messages WHERE item_id = ? AND id > ? AND author = 'claude' "
                        f"AND COALESCE(author_key, '') NOT IN ({','.join('?' * len(SYSTEM_AUTHOR_KEYS))}) AND COALESCE(category, '') = '' LIMIT 1",
                        (item_id, message_id, *SYSTEM_AUTHOR_KEYS)).fetchone()
    if said is not None:
        return True
    wrote = conn.execute("SELECT 1 FROM work_write_actors WHERE item_id = ? AND at > ? LIMIT 1", (item_id, created_at)).fetchone()
    return wrote is not None


def untold(conn: sqlite3.Connection, item_id: int) -> bool:
    row = conn.execute("SELECT i.joe_seq > COALESCE((SELECT t.cursor FROM work_sends t WHERE t.list_key = i.list_key), 0) FROM work_items i WHERE i.id = ?", (item_id,)).fetchone()
    return bool(row and row[0])


def claim(conn: sqlite3.Connection, message: Mapping[str, Any], now: float) -> Optional[str]:
    taken = int(message["retell_n"]) + 1
    if taken >= len(SCHEDULE_S):
        cur = conn.execute("UPDATE work_messages SET retell_mark = ?, retell_next_at = NULL, retell_n = ? WHERE id = ? AND retell_mark = ? AND retell_n = ?",
                           (EXHAUSTED, taken, message["id"], PENDING, message["retell_n"]))
        return EXHAUSTED if cur.rowcount == 1 else None
    after = max(float(message["created_at"]) + SCHEDULE_S[taken], now + MIN_GAP_S)
    cur = conn.execute("UPDATE work_messages SET retell_next_at = ?, retell_n = ? WHERE id = ? AND retell_mark = ? AND retell_n = ?",
                       (after, taken, message["id"], PENDING, message["retell_n"]))
    return PENDING if cur.rowcount == 1 else None


def end(conn: sqlite3.Connection, message_id: int, mark: str) -> bool:
    return conn.execute("UPDATE work_messages SET retell_mark = ?, retell_next_at = NULL WHERE id = ? AND retell_mark = ?", (mark, message_id, PENDING)).rowcount == 1
