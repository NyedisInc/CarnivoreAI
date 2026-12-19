
from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.stuck import routes as stuck_routes
from src.api.auth import require_auth
from src.api.peer_auth import require_peer_sessions
from src.core.stuck import allow_store, constants as C, expected
from src.core.stuck.expected_store import ExpectedStore
from src.core.stuck.allow import AllowListError, check_patterns
from src.core.stuck.model import StuckItem

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


class _Manager:
    def __init__(self, stuck):
        self._attention_watcher = SimpleNamespace(observation_for=lambda sid, now=None: SimpleNamespace(
            evidence=SimpleNamespace(stuck=stuck), stale=False, observed_at=NOW))

    async def get_session_info(self, session_id):
        return None if session_id == "ses_none" else SimpleNamespace(
            agent_family=None, session=SimpleNamespace(id=session_id), session_uuid=None if session_id == "ses_bare" else "uuid-" + session_id)


@pytest.fixture
def client(monkeypatch, tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"keep": 1}))
    monkeypatch.setattr(allow_store, "config_path", lambda: config)
    monkeypatch.setattr(stuck_routes, "refuse_remote", lambda *a, **k: None)
    import src.api.parked_work_listing as listing
    monkeypatch.setattr(listing, "fresh_claude_observation", lambda w, i, n: w.observation_for("x"))
    app = FastAPI()
    app.include_router(stuck_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: None
    app.dependency_overrides[require_peer_sessions] = lambda: None
    app.state.session_manager = _Manager((StuckItem(C.KIND_LONG_SHELL, NOW, "make build", (7,), "a", "make build"),))
    return TestClient(app), config


def test_stuck_read_matches_the_listing(client):
    http, _ = client
    body = http.get("/api/v1/sessions/ses_1/stuck").json()
    assert body["measured"] is True
    assert body["items"] == [{"id": body["items"][0]["id"], "kind": "long_shell", "since": "2026-12-11T12:00:00Z", "detail": "make build",
                              "pids": [7]}]
    assert len(body["items"][0]["id"]) == C.EXPECTED_KEY_CHARS and body["expected"] == []
    assert http.get("/api/v1/sessions/ses_none/stuck").status_code == 404


def test_unmeasured_session_answers_measured_false(client):
    http, _ = client
    http.app.state.session_manager = _Manager(None)
    assert http.get("/api/v1/sessions/ses_1/stuck").json() == {"measured": False, "items": [], "expected": []}


def test_allow_list_round_trip_through_the_config_writer(client):
    http, config = client
    assert http.get("/api/v1/stuck/allow").json() == {"patterns": []}
    put = http.put("/api/v1/stuck/allow", json={"patterns": [" rsync ", "RSYNC", "scp"]})
    assert put.status_code == 200 and put.json() == {"patterns": ["rsync", "scp"]}
    assert http.get("/api/v1/stuck/allow").json() == {"patterns": ["rsync", "scp"]}
    assert json.loads(config.read_text())["keep"] == 1


def test_allow_list_refuses_bad_patterns_and_writes_nothing(client):
    http, config = client
    before = config.read_text()
    assert http.put("/api/v1/stuck/allow", json={"patterns": [" "]}).status_code == 400
    assert http.put("/api/v1/stuck/allow", json={"patterns": ["x" * 500]}).status_code == 400
    assert config.read_text() == before


def test_check_patterns_limits():
    with pytest.raises(AllowListError):
        check_patterns(["a"] * (C.MAX_ALLOW_PATTERNS + 1))
    assert check_patterns([]) == []


class _Publisher:
    def __init__(self):
        self.wakes = 0

    def wake(self):
        self.wakes += 1


@pytest.fixture
def marks(client, monkeypatch, tmp_path):
    http, _ = client
    monkeypatch.setattr(expected, "_STORE", ExpectedStore(tmp_path / "expected.db"))
    http.app.state.listing_publisher = _Publisher()
    monkeypatch.setattr(expected, "known_session_uuids", lambda: None)
    return http


def _item_id(http) -> str:
    return http.get("/api/v1/sessions/ses_1/stuck").json()["items"][0]["id"]


def test_mark_moves_the_item_out_of_the_list_and_wakes_every_client(marks):
    item_id = _item_id(marks)
    body = marks.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": item_id}).json()
    assert body["items"] == [] and [e["id"] for e in body["expected"]] == [item_id]
    assert marks.app.state.listing_publisher.wakes == 1
    assert marks.get("/api/v1/sessions/ses_1/stuck").json()["expected"][0]["detail"] == "make build"


def test_mark_and_undo_are_idempotent_and_undo_brings_the_item_back(marks):
    item_id = _item_id(marks)
    url = "/api/v1/sessions/ses_1/stuck/expected"
    assert marks.post(url, json={"item_id": item_id}).status_code == 200
    again = marks.post(url, json={"item_id": item_id})
    assert again.status_code == 200 and again.json()["items"] == []
    undone = marks.delete(f"{url}/{item_id}")
    assert undone.status_code == 200 and [i["id"] for i in undone.json()["items"]] == [item_id] and undone.json()["expected"] == []
    assert marks.delete(f"{url}/{item_id}").status_code == 200
    assert marks.delete(f"{url}/never-stored").status_code == 200


def test_an_unknown_item_or_session_is_a_404_and_writes_nothing(marks):
    assert marks.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": "nope"}).status_code == 404
    assert marks.post("/api/v1/sessions/ses_none/stuck/expected", json={"item_id": "nope"}).status_code == 404
    assert marks.delete("/api/v1/sessions/ses_none/stuck/expected/x").status_code == 404
    assert marks.app.state.listing_publisher.wakes == 0
    marks.app.state.session_manager = _Manager(None)
    assert marks.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": "x"}).status_code == 404


def test_a_session_with_no_saved_record_cannot_keep_a_mark(marks):
    item_id = _item_id(marks)
    assert marks.post("/api/v1/sessions/ses_bare/stuck/expected", json={"item_id": item_id}).status_code == 409
    assert marks.delete(f"/api/v1/sessions/ses_bare/stuck/expected/{item_id}").status_code == 409


def test_a_remote_session_is_refused_like_the_read(marks, monkeypatch):
    from fastapi import HTTPException

    def refuse(*_a, **_k):
        raise HTTPException(status_code=409, detail="remote")

    monkeypatch.setattr(stuck_routes, "refuse_remote", refuse)
    assert marks.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": "x"}).status_code == 409
    assert marks.delete("/api/v1/sessions/ses_1/stuck/expected/x").status_code == 409


def test_an_unwritable_store_answers_503_and_the_item_stays(marks, monkeypatch, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    monkeypatch.setattr(expected, "_STORE", ExpectedStore(blocker / "e.db"))
    resp = marks.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": _item_id(marks)})
    assert resp.status_code == 503
    assert len(marks.get("/api/v1/sessions/ses_1/stuck").json()["items"]) == 1


def test_a_mark_made_under_one_session_never_reaches_another(marks):
    marks.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": _item_id(marks)})
    other = marks.get("/api/v1/sessions/ses_2/stuck").json()
    assert len(other["items"]) == 1 and other["expected"] == []


def test_the_write_routes_are_owner_only_and_fenced_from_api_keys():
    from src.core.api_keys import fence

    app = FastAPI()
    app.include_router(stuck_routes.router, prefix="/api/v1")
    app.state.session_manager = _Manager(())
    http = TestClient(app)
    assert http.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": "x"}).status_code in (401, 403)
    assert http.delete("/api/v1/sessions/ses_1/stuck/expected/x").status_code in (401, 403)
    assert fence.fenced_family("/api/v1/sessions/ses_1/stuck/expected")
    assert fence.fenced_family("/api/v1/sessions/ses_1/stuck/expected/abc")
    assert fence.fenced_family("/api/v1/sessions/ses_1/stuck") is None
