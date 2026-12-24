
from __future__ import annotations

import time
from contextlib import closing
from datetime import datetime, timedelta, timezone

from src.plugins.taskmanager import claim_expiry
from tests.python.cplugs.taskmanager.test_task_manager_claims import claimant, claimed
from tests.python.cplugs.taskmanager.test_task_manager_lifecycle import status
from tests.python.cplugs.taskmanager.test_task_manager_mcp import call, huddle_store, manager  # noqa: F401


def _future(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def test_setting_a_timer_drops_the_claim_and_reads_scheduled(manager):
    item = claimed(manager)
    ok, _ = call(manager, "task_manager_update", {"item": item, "fire_at": _future(48)})
    assert ok
    assert claimant(manager, item) == ""
    assert status(manager, item) == "scheduled"


def test_a_claim_idle_six_hours_drops_itself(manager):
    item = claimed(manager)
    store = huddle_store(manager)
    assert store.expire_idle_claims(time.time() + claim_expiry.IDLE_S - 60) == []
    assert status(manager, item) == "working"
    assert store.expire_idle_claims(time.time() + claim_expiry.IDLE_S + 60) == [item]
    assert claimant(manager, item) == "" and status(manager, item) == "open"
    with closing(store._connect(False)) as conn:
        line = conn.execute("SELECT text FROM work_messages WHERE item_id = ? AND category = 'status' ORDER BY id DESC LIMIT 1",
                            (item,)).fetchone()[0]
    assert "6 hours" in line


def test_the_next_expiry_is_the_holders_last_activity_plus_six_hours(manager):
    before = time.time()
    claimed(manager)
    due = huddle_store(manager).next_claim_expiry()
    assert due is not None and before + claim_expiry.IDLE_S - 5 <= due <= time.time() + claim_expiry.IDLE_S + 5


def test_a_todo_with_a_one_time_timer_reads_scheduled(manager):
    ok, item = call(manager, "task_manager_add", {"list": "12", "text": "check the printer", "state": "todo", "fire_at": _future(24)})
    assert ok
    assert status(manager, item["id"]) == "scheduled"


def test_a_todo_with_a_repeat_stays_todo_since_the_back_burner_pauses_it(manager):
    ok, item = call(manager, "task_manager_add", {"list": "12", "text": "weekly look", "state": "todo",
                                                  "repeat": {"freq": "daily", "time": "09:00"}})
    assert ok
    assert status(manager, item["id"]) == "todo"
