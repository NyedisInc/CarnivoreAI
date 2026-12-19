
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.attention_routes import router
from src.api.auth import require_auth
from src.core.app_alerts import kinds
from src.core.screens import alert as alert_module
from src.core.screens.store import NewScreenStore

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


def client_for(path_of):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    if path_of is not None:
        app.state.new_screens_path = path_of
    app.dependency_overrides[require_auth] = lambda: {}
    return TestClient(app), app


def test_the_route_needs_auth_lists_newest_first_and_bounds_limit(tmp_path):
    path = tmp_path / "new_screens.db"
    store = NewScreenStore(path)
    store.record("a", "old shape", "dialog_other", "claude", NOW.replace(hour=1))
    store.record("b", "Choose option", "waiting_no_dialog", "codex", NOW)
    client, app = client_for(lambda: path)
    body = client.get("/api/v1/sessions/attention/new-screens?limit=1").json()
    assert body["available"] is True and [s["hash"] for s in body["screens"]] == ["b"]
    assert body["screens"][0]["skeleton"] == "Choose option" and body["screens"][0]["family"] == "codex"
    assert client.get("/api/v1/sessions/attention/new-screens?limit=201").status_code == 422
    app.dependency_overrides.clear()
    assert client.get("/api/v1/sessions/attention/new-screens").status_code == 401


def test_the_route_answers_unavailable_before_the_watcher_starts():
    client, _ = client_for(None)
    assert client.get("/api/v1/sessions/attention/new-screens").json() == {"available": False, "screens": []}


def test_the_alert_is_one_info_fyi_with_no_action(monkeypatch):
    seen = {}
    monkeypatch.setattr(alert_module.service, "raise_alert", lambda key, **kw: seen.update(key=key, **kw))
    alert_module.raise_new_screen_alert("ab12cd34ef56ab12", "waiting_no_dialog", "claude")
    assert seen["key"] == "screens.new.ab12cd34ef56ab12" and seen["severity"] == "info"
    assert seen["params"] == {"trigger": "waiting_no_dialog", "family": "claude"}
    declared = kinds.BY_TITLE[seen["title_key"]]
    assert declared.kind == kinds.FYI and not declared.actions
