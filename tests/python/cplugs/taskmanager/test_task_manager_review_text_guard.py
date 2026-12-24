
from __future__ import annotations

import pytest

from src.plugins.taskmanager.rules import TaskManagerInvalid
from tests.python.cplugs.taskmanager.test_task_manager_mcp import call, huddle_store, manager  # noqa: F401


def _item(manager) -> tuple:
    store = huddle_store(manager)
    return store, store.add("12", "work", actor="joe")["id"]


def test_agent_review_with_no_text_is_refused_naming_both_fields(manager):
    store, item = _item(manager)
    ok, text = call(manager, "task_manager_update", {"item": item, "state": "review"})
    assert not ok and "task_manager_invalid" in text and "review_text_needed" in text
    assert "review_summary" in text and "review_description" in text
    assert store.item(item)["state"] == "open"


def test_the_refusal_names_only_the_missing_field(manager):
    store, item = _item(manager)
    ok, text = call(manager, "task_manager_update", {"item": item, "state": "review", "review_summary": "shipped the fix"})
    assert not ok and "review_description" in text and "review_text_needed" in text and "missing: review_summary" not in text
    ok, out = call(manager, "task_manager_update", {"item": item, "state": "review", "review_summary": "shipped the fix",
                                                    "review_description": "what changed and where to look"})
    assert ok and out["state"] == "review"


def test_text_already_stored_counts_after_the_same_write(manager):
    store, item = _item(manager)
    assert call(manager, "task_manager_update", {"item": item, "review_summary": "s", "review_description": "d"})[0]
    ok, out = call(manager, "task_manager_update", {"item": item, "state": "review"})
    assert ok and out["state"] == "review"


def test_the_store_error_carries_the_rule_and_the_owner_is_never_refused(manager):
    store, item = _item(manager)
    with pytest.raises(TaskManagerInvalid) as caught:
        store.update(item, actor="claude", state="review")
    assert caught.value.rule == "review_text_needed"
    assert store.update(item, actor="joe", state="review")["state"] == "review"
