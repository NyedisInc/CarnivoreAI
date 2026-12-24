
from __future__ import annotations

from src.plugins.taskmanager.rules import JOE
from tests.python.cplugs.taskmanager.test_task_manager_mcp import call, huddle_store, manager  # noqa: F401


def _park_on(manager, item: int, other: int) -> None:  # noqa: F811
    ok, text = call(manager, "task_manager_update", {"item": item, "state": "waiting", "waiting_on": "the printer fix", "wait_kind": "session",
                                                     "wait_check": {"kind": "item_state", "item": other, "state": "review"}})
    assert ok, text


def test_the_wait_names_the_task_it_watches_and_that_task_lists_its_waiter(manager):
    store = huddle_store(manager)
    other = store.add("12", "fix the printer", actor=JOE)["id"]
    store.update(other, actor=JOE, title="Printer fix")
    item = store.add("12", "reprint the labels", actor=JOE)["id"]
    store.update(item, actor=JOE, title="Reprint labels")
    _park_on(manager, item, other)
    wait = store.item(item)["wait"]
    assert (wait["check_item"], wait["check_item_title"], wait["check_state"]) == (other, "Printer fix", "review")
    assert store.item(other)["waited_on_by"] == [{"id": item, "title": "Reprint labels"}]


def test_a_task_nobody_waits_on_carries_no_waited_on_by(manager):
    store = huddle_store(manager)
    item = store.add("12", "alone", actor=JOE)["id"]
    assert "waited_on_by" not in store.item(item)


def test_a_timed_check_carries_its_next_run(manager):
    store = huddle_store(manager)
    item = store.add("12", "wait for the build", actor=JOE)["id"]
    ok, text = call(manager, "task_manager_update", {"item": item, "state": "waiting", "waiting_on": "the build", "wait_kind": "install",
                                                     "wait_check": {"kind": "file_exists", "path": "/tmp/never-there-3596"}})
    assert ok, text
    assert store.item(item)["wait"]["check_next_at"] is not None


def test_a_session_wait_with_no_check_is_refused_and_names_item_state(manager):
    item = huddle_store(manager).add("12", "wait for the other agent", actor=JOE)["id"]
    ok, text = call(manager, "task_manager_update", {"item": item, "state": "waiting", "waiting_on": "the other agent", "wait_kind": "session"})
    assert not ok and "item_state" in text and "session_wait_needs_check" in text
