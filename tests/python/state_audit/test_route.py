
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.attention_routes import router
from src.api.auth import require_auth
from tests.python.state_audit.test_recorder import DAY2, obs, rig


def client_for(app_state_value):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    if app_state_value is not None:
        app.state.state_audit = app_state_value
    return TestClient(app), app


def test_the_route_needs_auth_and_answers_unavailable_with_no_audit():
    client, app = client_for(None)
    assert client.get("/api/v1/sessions/attention/state-audit").status_code == 401
    app.dependency_overrides[require_auth] = lambda: {}
    assert client.get("/api/v1/sessions/attention/state-audit").json() == {
        "available": False, "days": [], "open_unknown": []}


def test_the_route_reports_counts_and_open_unknowns_and_bounds_days(tmp_path):
    audit, clock, path = rig(tmp_path)
    audit.observe("s1", obs("unknown", "registry_absent", "none", "claude", DAY2))
    audit.observe("s1", obs("unknown", "registry_absent", "none", "claude", DAY2))
    client, app = client_for((audit, lambda: path))
    app.dependency_overrides[require_auth] = lambda: {}
    body = client.get("/api/v1/sessions/attention/state-audit?days=3").json()
    assert body["available"] is True
    assert body["days"][0]["rows"][0] == {"state": "unknown", "reason": "registry_absent", "tier": "none",
                                          "family": "claude", "count": 2}
    assert body["open_unknown"][0]["session_id"] == "s1"
    assert client.get("/api/v1/sessions/attention/state-audit?days=31").status_code == 422
    assert client.get("/api/v1/sessions/attention/state-audit?days=0").status_code == 422
