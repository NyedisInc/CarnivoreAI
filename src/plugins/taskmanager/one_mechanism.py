
from __future__ import annotations

import sqlite3
from typing import Mapping, Optional

from src.plugins.taskmanager import rules, triggers

RULE = "one_mechanism"

_PARK_ON_TIMER = ("a task holds a wait or a timer, never both (rule one_mechanism): this task already has a timer. A known time is a "
                  "timer: keep it and leave the task open (it reads scheduled). An unknown end is a wait: send fire_at \"\" in this same "
                  "call to drop the timer and park it.")
_TIMER_ON_WAIT = ("a task holds a wait or a timer, never both (rule one_mechanism): this task is waiting. A known time is a timer: "
                  "send state open (or todo) with fire_at in this same call to end the wait. An unknown end stays a wait: give it a "
                  "wait_check or expect_by instead of a timer.")


def _one_time_timer_after(conn: sqlite3.Connection, item_id: int, change: Optional[triggers.Plan]) -> bool:
    row = conn.execute("SELECT fired_at, paused, repeat_rule, last_error FROM work_item_triggers WHERE item_id = ?", (item_id,)).fetchone()
    if change is not None:
        rule = (row["repeat_rule"] if row else None) if change.repeat is triggers.UNSET else change.repeat
        return triggers.arms(change) and not rule
    return row is not None and not row["repeat_rule"] and row["fired_at"] is None and not row["last_error"]


def check(conn: sqlite3.Connection, row: Mapping, actor: str, new_state: str, change: Optional[triggers.Plan], *, parks: bool) -> None:
    if actor != rules.CLAUDE or new_state != rules.WAITING:
        return
    if parks and _one_time_timer_after(conn, row["id"], change):
        raise rules.TaskManagerInvalid(_PARK_ON_TIMER, rule=RULE)
    if not parks and row["state"] == rules.WAITING and triggers.arms(change) and _one_time_timer_after(conn, row["id"], change):
        raise rules.TaskManagerInvalid(_TIMER_ON_WAIT, rule=RULE)
