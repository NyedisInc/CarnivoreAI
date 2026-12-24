
from __future__ import annotations

import sqlite3
from typing import Mapping

from src.plugins.taskmanager import rules
from src.plugins.taskmanager.rules import JOE, TaskManagerOpenQuestions


def open_question_count(conn: sqlite3.Connection, item_id: int) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM work_messages WHERE item_id = ? AND kind = ? AND answered = 0", (item_id, rules.QUESTION)).fetchone()[0])


def mark_closed_anyway(conn: sqlite3.Connection, row: Mapping[str, object], new_state: str, actor: str, *, confirmed: bool) -> int:
    if not confirmed or actor != JOE or new_state not in rules.APPROVED_STATES or row["state"] in rules.APPROVED_STATES:
        return 0
    return conn.execute("UPDATE work_messages SET closed_open = 1 WHERE item_id = ? AND kind = ? AND answered = 0 AND closed_open = 0",
                        (int(row["id"]), rules.QUESTION)).rowcount  # type: ignore[call-overload]


def mark_question_on_closed(conn: sqlite3.Connection, row: Mapping[str, object], message_id: int) -> bool:
    if row["state"] not in rules.APPROVED_STATES:
        return False
    conn.execute("UPDATE work_messages SET closed_open = 1 WHERE id = ?", (message_id,))
    return True


def check(conn: sqlite3.Connection, row: Mapping[str, object], new_state: str, actor: str, *, guarded: bool) -> None:
    if not guarded or actor != JOE or new_state not in rules.APPROVED_STATES or row["state"] in rules.APPROVED_STATES:
        return
    count = open_question_count(conn, int(row["id"]))  # type: ignore[call-overload]
    if count:
        raise TaskManagerOpenQuestions(count)
