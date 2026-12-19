
from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth import require_auth
from src.plugins.host import routes as host_routes, runtime

BASE = "/api/v1/cplugs/sessionchat"
ROUTES: List[Tuple[str, str]] = [("GET", "/sessions/ses_1/rows"), ("POST", "/sessions/ses_1/rows"), ("POST", "/rows/cr_1/leave-it"),
                                 ("POST", "/rows/cr_1/send-it"), ("POST", "/rows/cr_1/send-again"),
                                 ("POST", "/rows/cr_1/send-now"), ("POST", "/rows/cr_1/drop")]


@pytest.fixture
def app(tmp_path: Path) -> FastAPI:
    app = FastAPI()
    host = runtime.install(app, tmp_path)
    host.publish = lambda *_a, **_k: None
    app.include_router(host_routes.router, prefix="/api/v1")
    return app


def _call(client: TestClient, method: str, path: str):
    return client.request(method, BASE + path, json={"text": "hi"} if method == "POST" and path.endswith("/rows") else None)


def _db_files(root: Path) -> List[Path]:
    return list(root.rglob("sessionchat.db*"))


def test_every_route_needs_a_token(app: FastAPI, tmp_path: Path) -> None:
    with TestClient(app) as anonymous:
        for method, path in ROUTES:
            assert _call(anonymous, method, path).status_code == 401, path
    assert _db_files(tmp_path) == []


def test_every_route_answers_409_while_off_and_creates_no_db(app: FastAPI, tmp_path: Path) -> None:
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    with TestClient(app) as client:
        assert client.get("/api/v1/cplugs/sessionchat").json()["enabled"] is False
        for method, path in ROUTES:
            answer = _call(client, method, path)
            assert answer.status_code == 409 and answer.json()["detail"]["code"] == "cplug_disabled", path
        assert client.post(BASE + "/sessions/ses_1/rows", json={}).status_code == 409
    assert _db_files(tmp_path) == []


def test_the_control_switched_on_the_routes_get_past_the_gate(app: FastAPI) -> None:
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    with TestClient(app) as client:
        row = client.get("/api/v1/cplugs/sessionchat").json()
        grants = {k: v for k, v in row["permissions"].items()}
        on = client.put("/api/v1/cplugs/sessionchat", json={"revision": row["revision"], "enabled": True, "grants": grants})
        assert on.status_code == 200, on.text
        answer = client.get(BASE + "/sessions/ses_1/rows")
        detail = answer.json().get("detail")
        assert not (isinstance(detail, dict) and detail.get("code") == "cplug_disabled")
