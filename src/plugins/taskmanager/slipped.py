
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List

from src.plugins.taskmanager import lane, lifecycle, rules, viewed, waits
from src.plugins.taskmanager.wire import ITEM_COLS, MSG_COLS, item_dict, message_dict

QUESTION, THIN_REVIEW, LATE_WAIT = "question", "thin_review", "late_wait"
THIN_REVIEW_CHARS = 80
THIN_REVIEW_DAYS = 30
SECONDS_PER_DAY = 86400
MAX_ITEMS = 200
EVERY_LIST = rules.ALL_LIST


def _late_waits(conn: sqlite3.Connection, now: float) -> set:
    live = ",".join(f"'{status}'" for status in waits.LIVE)
    rows = conn.execute(
        "SELECT w.item_id FROM work_item_waits w WHERE w.legacy = 0 AND w.id = (SELECT MAX(id) FROM work_item_waits WHERE item_id = w.item_id AND legacy = 0) "
        f"AND ((w.status IN ({live}) AND w.expect_by < ?) OR w.status = ?)", (now, waits.EXPIRED)).fetchall()
    return {r[0] for r in rows}


def reasons(conn: sqlite3.Connection, list_key: str, now: float) -> Dict[int, List[str]]:
    where, args = ("", ()) if list_key == EVERY_LIST else (" AND list_key = ?", (list_key,))
    rows = conn.execute(f"SELECT id, state, review_description, updated_at FROM work_items WHERE deleted = 0 AND {lane.visible_sql()}{where}", args).fetchall()
    closed = [r for r in rows if r["state"] in rules.APPROVED_STATES]
    asking = lifecycle.asking_ids(conn, [r["id"] for r in closed])
    late = _late_waits(conn, now)
    out: Dict[int, List[str]] = {}
    recent = now - THIN_REVIEW_DAYS * SECONDS_PER_DAY
    for r in closed:
        thin = len((r["review_description"] or "").strip()) < THIN_REVIEW_CHARS and (r["updated_at"] or 0) >= recent
        found = ([QUESTION] if r["id"] in asking else []) + ([THIN_REVIEW] if thin else [])
        if found:
            out[r["id"]] = found
    for r in rows:
        if r["state"] not in rules.APPROVED_STATES and r["id"] in late:
            out[r["id"]] = [LATE_WAIT]
    return out


def _threads_of(conn: sqlite3.Connection, ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    threads: Dict[int, List[Dict[str, Any]]] = {i: [] for i in ids}
    for m in conn.execute(f"SELECT {MSG_COLS} FROM work_messages WHERE item_id IN (SELECT value FROM json_each(?)) ORDER BY id", (json.dumps(sorted(ids)),)):
        threads[m["item_id"]].append(message_dict(m))
    return threads


def read(conn: sqlite3.Connection, list_key: str, now: float, limit: int = MAX_ITEMS) -> Dict[str, Any]:
    found = reasons(conn, list_key, now)
    if not found:
        return {"items": [], "truncated": False}
    newest = [r[0] for r in conn.execute("SELECT id FROM work_items WHERE id IN (SELECT value FROM json_each(?)) ORDER BY updated_at DESC, id DESC LIMIT ?",
                                         (json.dumps(sorted(found)), limit))]
    rows = conn.execute(f"SELECT {ITEM_COLS} FROM work_items WHERE id IN (SELECT value FROM json_each(?)) ORDER BY updated_at DESC, id DESC", (json.dumps(newest),)).fetchall()
    asking = lifecycle.asking_ids(conn, [r["id"] for r in rows])
    threads = _threads_of(conn, [r["id"] for r in rows])
    items = [{**item_dict(r, r["id"] in asking), "thread": threads[r["id"]], "slipped": found[r["id"]]} for r in rows]
    viewed.annotate(conn, items)
    for item in items:
        item["thread"] = []
    return {"items": items, "truncated": len(found) > limit}
