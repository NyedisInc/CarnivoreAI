
from __future__ import annotations

import time
from contextlib import closing
from pathlib import Path
from typing import Dict, List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth import require_auth
from src.plugins.host import runtime
from src.plugins.taskmanager import routes as huddle_routes, service, slipped
from src.plugins.taskmanager.store import TaskManagerStore
from tests.python.cplugs.owner import include_task_manager_routes, turn_on

BASE = "/api/v1/cplugs/huddle"
LONG_REVIEW = "Reviewed end to end: the rail sorts, filters and names slipped tasks; nothing is left open on this one."


@pytest.fixture
def rig(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(service, "project_names", lambda ctx: {"12": "carnivore"})
    app = FastAPI()
    include_task_manager_routes(app, huddle_routes.router)
    host = runtime.install(app, tmp_path)
    turn_on(host)
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    store = TaskManagerStore(host.storage("taskmanager"), notify=lambda key: None)
    with TestClient(app) as client:
        yield client, store


def _close(store: TaskManagerStore, title: str, review: str, list_key: str = "all") -> int:
    item = store.add(list_key, title, actor="joe")["id"]
    store.update(item, actor="joe", state="done", review_fields={"review_summary": "fixed", "review_description": review} if review else None)
    return item


def _wait(store: TaskManagerStore, item: int, status: str, expect_by: float) -> None:
    with closing(store.storage.connect(True)) as conn:
        conn.execute("INSERT INTO work_item_waits (item_id, waiting_on, kind, set_by, set_at, expect_by, deadline, status) VALUES (?, 'a vendor', 'vendor', 'claude', ?, ?, ?, ?)",
                     (item, time.time() - 7200, expect_by, expect_by + 900, status))
        conn.commit()


def _codes(client: TestClient, **params: str) -> Dict[int, List[str]]:
    body = client.get(f"{BASE}/slipped", params=params).json()
    assert "items" in body, body
    return {i["id"]: i["slipped"] for i in body["items"]}


def test_each_reason_is_named_and_a_clean_task_is_not(rig) -> None:
    client, store = rig
    asked = _close(store, "closed with a question", LONG_REVIEW)
    store.post(asked, "which branch?", actor="claude", kind="question")
    thin = _close(store, "closed thin", "ok")
    blank = _close(store, "closed blank", "")
    late = store.add("all", "open and late", actor="joe")["id"]
    _wait(store, late, "active", time.time() - 3600)
    expired = store.add("all", "open and expired", actor="joe")["id"]
    _wait(store, expired, "expired", time.time() + 3600)
    clean = _close(store, "closed clean", LONG_REVIEW)
    store.post(clean, "which branch?", actor="claude", kind="question")
    store.post(clean, "main", actor="joe")
    early = store.add("all", "open, wait not due", actor="joe")["id"]
    _wait(store, early, "active", time.time() + 3600)

    found = _codes(client)
    assert found[asked] == [slipped.QUESTION]
    assert found[thin] == [slipped.THIN_REVIEW] and found[blank] == [slipped.THIN_REVIEW]
    assert found[late] == [slipped.LATE_WAIT] and found[expired] == [slipped.LATE_WAIT]
    assert clean not in found and early not in found
    assert _codes(client, list="12") == {}
    assert set(_codes(client, list="all")) == set(found)


def test_a_short_card_line_over_a_full_review_is_not_thin(rig) -> None:
    client, store = rig
    full = _close(store, "closed with a full review", LONG_REVIEW)
    assert full not in _codes(client)


def _set(store: TaskManagerStore, item: int, column: str, value: object) -> None:
    with closing(store.storage.connect(True)) as conn:
        conn.execute(f"UPDATE work_items SET {column} = ? WHERE id = ?", (value, item))
        conn.commit()


def test_swarm_lane_old_thin_and_cap(rig) -> None:
    client, store = rig
    swarm = _close(store, "closed thin by the swarm", "ok")
    _set(store, swarm, "lane", "swarm")
    old = _close(store, "closed thin long ago", "ok")
    _set(store, old, "updated_at", time.time() - (slipped.THIN_REVIEW_DAYS + 1) * slipped.SECONDS_PER_DAY)
    recent = [_close(store, f"closed thin {n}", "ok") for n in range(3)]
    assert swarm not in _codes(client) and old not in _codes(client)
    assert set(_codes(client)) == set(recent)

    with closing(store._read_connection()) as conn:
        capped = slipped.read(conn, "all", time.time(), limit=2)
    assert capped["truncated"] is True and [i["id"] for i in capped["items"]] == sorted(recent, reverse=True)[:2]
    assert client.get(f"{BASE}/slipped").json()["truncated"] is False


def test_slipped_rows_carry_attached(rig) -> None:
    client, store = rig
    from src.plugins.taskmanager import board
    thin = _close(store, "closed thin with a board", "ok")
    store.post(thin, "board", actor="claude", kind="info", parts=board.parts_of({"slug": "20261217-x", "revision": "r1", "title": "t", "summary": "s"}))
    item = next(i for i in client.get(f"{BASE}/slipped").json()["items"] if i["id"] == thin)
    assert item["attached"] == {"boards": 1, "boards_new": 1, "files": 0, "files_new": 0} and item["thread"] == []
