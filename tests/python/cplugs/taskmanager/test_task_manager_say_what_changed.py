
from __future__ import annotations

import pytest

from src.plugins.taskmanager import lineage
from src.plugins.taskmanager.rules import TaskManagerInvalid
from tests.python.cplugs.taskmanager.test_task_manager_mcp import call, huddle_store, manager  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_waits import INSTALL


def _item_with_owner_reply(manager) -> tuple:
    store = huddle_store(manager)
    item = store.add("12", "work", actor="claude")["id"]
    store.post(item, "yes, start with the first one", actor="joe")
    return store, item


def test_a_state_change_after_an_unanswered_owner_message_is_refused_until_the_agent_replies(manager):
    store, item = _item_with_owner_reply(manager)
    ok, text = call(manager, "task_manager_update", {"item": item, "state": "todo"})
    assert not ok and "task_manager_invalid" in text and "say_what_changed" in text and "task_manager_reply" in text
    assert store.item(item)["state"] == "open"
    assert call(manager, "task_manager_reply", {"item": item, "text": "starting on the first one"})[0]
    ok, out = call(manager, "task_manager_update", {"item": item, "state": "todo"})
    assert ok and out["state"] == "todo"


def test_a_text_or_wait_change_is_refused_too_and_a_wait_update_is_the_same(manager):
    store, item = _item_with_owner_reply(manager)
    ok, text = call(manager, "task_manager_update", {"item": item, "text": "work, reworded"})
    assert not ok and "say_what_changed" in text
    ok, text = call(manager, "task_manager_update", {"item": item, "state": "waiting", **INSTALL})
    assert not ok and "say_what_changed" in text
    ok, text = call(manager, "task_manager_wait_update", {"item": item, "result": "cleared"})
    assert not ok and "say_what_changed" in text


def test_nothing_is_refused_when_the_owner_wrote_nothing_or_the_agent_spoke_last(manager):
    store = huddle_store(manager)
    item = store.add("12", "quiet", actor="claude")["id"]
    assert call(manager, "task_manager_update", {"item": item, "state": "todo"})[0]
    store.post(item, "a note to self", actor="joe", kind="comment")
    assert call(manager, "task_manager_update", {"item": item, "state": "open"})[0]
    store.post(item, "go", actor="joe")
    store.post(item, "on it", actor="claude")
    assert call(manager, "task_manager_update", {"item": item, "text": "quiet, edited"})[0]


def test_the_owner_and_the_system_are_never_refused(manager):
    store, item = _item_with_owner_reply(manager)
    assert store.update(item, actor="joe", state="todo")["state"] == "todo"
    store.post(item, "again", actor="joe")
    moved = store.update(item, actor="claude", state="open", decided=lineage.Decided(lineage.CARNIVORE, "wait_expired"))
    assert moved["state"] == "open"
    with pytest.raises(TaskManagerInvalid) as caught:
        store.post(item, "more", actor="joe")
        store.update(item, actor="claude", state="todo")
    assert caught.value.rule == "say_what_changed"
