
from __future__ import annotations

from src.plugins.taskmanager.rules import CLAUDE
from tests.python.cplugs.taskmanager.test_task_manager_focus import add, client, setup  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_review_lock import store_of

BASE = "/api/v1/cplugs/huddle"


def _rows(client) -> dict:
    return {r["id"]: r for r in client.get(f"{BASE}/lists/all").json()["items"]}


def test_only_a_close_anyway_keeps_the_question_in_needs_you(client, setup):
    store = store_of(setup)
    before, anyway = add(client, "all", "closed before the mark"), add(client, "all", "closed anyway")
    for item in (before, anyway):
        store.post(item, "which one?", actor=CLAUDE, kind="question")
    store.update(before, actor="joe", approve=True)
    assert client.patch(f"{BASE}/items/{anyway}", json={"approved": True, "confirm_open_questions": True}).status_code == 200
    rows = _rows(client)
    assert rows[before]["state"] == "done" and rows[before]["status"] != "question" and not rows[before]["needs_you"]
    assert rows[anyway]["status"] == "question" and rows[anyway]["needs_you"]
    assert store.summary()["lists"]["all"]["needs_you"] == 1
    store.post(anyway, "the first one", actor="joe")
    assert not _rows(client)[anyway]["needs_you"]


def test_a_question_posted_on_a_done_item_reaches_the_owner(client, setup):
    store = store_of(setup)
    item = add(client, "all", "ticked already")
    store.update(item, actor="joe", approve=True)
    posted = store.post(item, "which one?", actor=CLAUDE, kind="question")
    row = _rows(client)[item]
    assert posted["item"]["state"] == "done" and row["state"] == "done"
    assert row["status"] == "question" and row["needs_you"]
    assert store.summary()["lists"]["all"]["needs_you"] == 1
    store.post(item, "the first one", actor="joe")
    assert not _rows(client)[item]["needs_you"]
