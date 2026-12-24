
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.plugins.taskmanager.rules import JOE
from tests.python.cplugs.taskmanager.test_task_manager_lifecycle import status
from tests.python.cplugs.taskmanager.test_task_manager_mcp import call, huddle_store, manager  # noqa: F401

PARK = {"state": "waiting", "waiting_on": "the vendor's reply", "wait_kind": "vendor"}


def _future(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _timed(manager) -> int:  # noqa: F811
    item = huddle_store(manager).add("12", "call the printer vendor", actor=JOE)
    assert call(manager, "task_manager_update", {"item": item["id"], "fire_at": _future(24)})[0]
    return item["id"]


def test_a_park_on_a_task_with_a_timer_is_refused_and_names_both_ways(manager):
    item = _timed(manager)
    ok, text = call(manager, "task_manager_update", {"item": item, **PARK})
    assert not ok
    assert "one_mechanism" in text and "fire_at" in text
    assert status(manager, item) == "scheduled"


def test_a_park_that_cancels_the_timer_in_the_same_call_is_allowed(manager):
    item = _timed(manager)
    ok, _ = call(manager, "task_manager_update", {"item": item, **PARK, "fire_at": ""})
    assert ok and huddle_store(manager).item(item)["state"] == "waiting"


def test_a_timer_on_a_waiting_task_is_refused(manager):
    item = huddle_store(manager).add("12", "wait for the vendor", actor=JOE)
    assert call(manager, "task_manager_update", {"item": item["id"], **PARK})[0]
    ok, text = call(manager, "task_manager_update", {"item": item["id"], "fire_at": _future(24)})
    assert not ok and "one_mechanism" in text


def test_the_owner_is_never_refused(manager):
    item = huddle_store(manager).add("12", "wait for the vendor", actor=JOE)
    assert call(manager, "task_manager_update", {"item": item["id"], **PARK})[0]
    huddle_store(manager).update(item["id"], actor=JOE, fire_at=_future(24))
