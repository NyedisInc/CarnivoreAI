
from __future__ import annotations

import sqlite3
from typing import List, Optional, Set, Tuple

from src.plugins.taskmanager import lifecycle, rules, status_lines

IDLE_S = 6 * 3600.0
DETAIL = "no activity from it for 6 hours"

_LAST_ACTIVITY_SQL = (
    "MAX("
    "COALESCE((SELECT MAX(w.at) FROM work_write_actors w WHERE w.item_id = i.id AND w.actor_key = i.claude_working_by "
    f"AND w.op != '{lifecycle.PICKUP_OP}'), 0), "
    "COALESCE((SELECT MAX(m.created_at) FROM work_messages m WHERE m.item_id = i.id AND m.author_key = i.claude_working_by), 0), "
    "CASE WHEN NOT EXISTS (SELECT 1 FROM work_write_actors w2 WHERE w2.item_id = i.id AND w2.actor_key = i.claude_working_by) "
    "THEN i.updated_at ELSE 0 END)"
)
_CLAIMED_WHERE = "i.claude_working = 1 AND i.claude_working_by != '' AND i.deleted = 0"


def next_due(conn: sqlite3.Connection) -> Optional[float]:
    row = conn.execute(f"SELECT MIN({_LAST_ACTIVITY_SQL}) FROM work_items i WHERE {_CLAIMED_WHERE}").fetchone()
    return None if row is None or row[0] is None else float(row[0]) + IDLE_S


def expire(conn: sqlite3.Connection, now: float) -> Tuple[List[int], Set[str]]:
    rows = conn.execute(f"SELECT i.id, i.list_key, {_LAST_ACTIVITY_SQL} AS last FROM work_items i WHERE {_CLAIMED_WHERE} "
                        "AND last <= ? ORDER BY last", (now - IDLE_S,)).fetchall()
    for item_id, _key, _last in rows:
        lifecycle.end_claim(conn, item_id)
        status_lines.post(conn, item_id, lifecycle.WORKING, rules.OPEN, by=rules.CARNIVORE_KEY, now=now, detail=DETAIL)
    return [r[0] for r in rows], {r[1] for r in rows}
