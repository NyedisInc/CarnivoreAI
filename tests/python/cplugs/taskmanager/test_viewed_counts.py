
from __future__ import annotations

from pathlib import Path
from typing import List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth import require_auth
from src.plugins.host import runtime
from src.plugins.taskmanager import board, files, routes as huddle_routes, service
from src.plugins.taskmanager.store import TaskManagerStore
from tests.python.cplugs.owner import include_task_manager_routes, turn_on

BASE = "/api/v1/cplugs/huddle"
SLUG = "20261217-large-view"


@pytest.fixture
def rig(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(service, "project_names", lambda ctx: {"12": "carnivore"})
    app = FastAPI()
    include_task_manager_routes(app, huddle_routes.router)
    host = runtime.install(app, tmp_path)
    published: List[str] = []
    host.publish = published.append
    turn_on(host)
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    store = TaskManagerStore(host.storage("taskmanager"), notify=lambda key: None)
    item = store.add("all", "review the large view", actor="joe")["id"]
    with TestClient(app) as client:
        yield client, published, store, item


def _card(revision: str) -> str:
    return board.parts_of({"slug": SLUG, "revision": revision, "title": "large view", "summary": "s"})


def _stored(store: TaskManagerStore, item: int, name: str, data: bytes) -> dict:
    saved = files.save(store.storage, item, name, data)
    return files.describe(store.storage, item, saved["id"])


def _attached(client: TestClient, item: int) -> dict:
    items = client.get(f"{BASE}/lists/all").json()["items"]
    return next(i for i in items if i["id"] == item).get("attached")


def test_unviewed_counts_follow_the_viewed_record(rig) -> None:
    client, published, store, item = rig
    store.post(item, "board", actor="claude", kind="info", parts=_card("r1"))
    plan = _stored(store, item, "plan.pdf", b"%PDF-1")
    mine = _stored(store, item, "mine.txt", b"mine")
    store.post(item, "file", actor="claude", kind="info", parts=files.parts_of([plan]))
    store.post(item, "my own", actor="joe", parts=files.parts_of([mine]))
    assert _attached(client, item) == {"boards": 1, "boards_new": 1, "files": 2, "files_new": 1}

    published.clear()
    done = client.post(f"{BASE}/viewed", json={"kind": "board", "ref": f"{SLUG}@r1"})
    assert done.status_code == 200 and done.json()["kind"] == "board"
    assert "cplug.taskmanager.list:all" in published
    assert _attached(client, item) == {"boards": 1, "boards_new": 0, "files": 2, "files_new": 1}

    store.post(item, "board r2", actor="claude", kind="info", parts=_card("r2"))
    assert _attached(client, item)["boards_new"] == 1

    assert client.post(f"{BASE}/viewed", json={"kind": "file", "ref": plan["id"]}).status_code == 200
    assert _attached(client, item)["files_new"] == 0
    assert client.post(f"{BASE}/viewed", json={"kind": "file", "ref": "deadbeef"}).status_code == 404
    entries = client.get(f"{BASE}/items/{item}/attachments").json()["entries"]
    assert [e["viewed"] for e in entries if e["ref"] == plan["id"]] == [True]


def test_a_repeat_open_writes_and_notifies_nothing(rig) -> None:
    client, published, store, item = rig
    store.post(item, "board", actor="claude", kind="info", parts=_card("r1"))
    first = client.post(f"{BASE}/viewed", json={"kind": "board", "ref": f"{SLUG}@r1"}).json()
    published.clear()
    again = client.post(f"{BASE}/viewed", json={"kind": "board", "ref": f"{SLUG}@r1"}).json()
    assert published == [] and again["viewed_at"] == first["viewed_at"] and again["lists"] == first["lists"]
