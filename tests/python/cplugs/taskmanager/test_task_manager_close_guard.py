
from __future__ import annotations

from src.plugins.taskmanager.rules import CLAUDE
from tests.python.cplugs.taskmanager.test_task_manager_focus import add, client, setup  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_review_lock import store_of

BASE = "/api/v1/cplugs/huddle"


def _asked(client, setup, count: int = 1) -> int:
    item = add(client, "all", "ship it")
    store = store_of(setup)
    for n in range(count):
        store.post(item, f"which one {n}?", actor=CLAUDE, kind="question")
    return item


def test_the_tick_is_refused_with_the_count_until_the_request_confirms(client, setup):
    item = _asked(client, setup)
    refused = client.patch(f"{BASE}/items/{item}", json={"approved": True})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["code"] == "open_questions" and detail["count"] == 1 and "confirm_open_questions" in detail["detail"]
    assert client.get(f"{BASE}/lists/all").json()["items"][0]["state"] != "done"
    closed = client.patch(f"{BASE}/items/{item}", json={"approved": True, "confirm_open_questions": True})
    assert closed.status_code == 200 and closed.json()["state"] == "done"


def test_an_item_with_no_open_question_closes_without_the_flag(client, setup):
    item = add(client, "all", "plain")
    assert client.patch(f"{BASE}/items/{item}", json={"approved": True}).status_code == 200


def test_a_closed_item_keeps_its_open_question_in_needs_you_until_it_is_answered(client, setup):
    item = _asked(client, setup)
    assert client.patch(f"{BASE}/items/{item}", json={"approved": True, "confirm_open_questions": True}).status_code == 200
    row = next(r for r in client.get(f"{BASE}/lists/all").json()["items"] if r["id"] == item)
    assert row["state"] == "done" and row["status"] == "question" and row["needs_you"] and row["needs_action"] == "answer"
    assert store_of(setup).summary()["lists"]["all"]["needs_you"] == 1
    store_of(setup).post(item, "the first one", actor="joe")
    row = next(r for r in client.get(f"{BASE}/lists/all").json()["items"] if r["id"] == item)
    assert not row["needs_you"]
    assert store_of(setup).summary()["lists"]["all"]["needs_you"] == 0
