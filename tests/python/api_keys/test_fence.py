
from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.api.error_response import sentence_for
from src.core.api_keys import fence
from tests.python.api_keys.conftest import bearer
from tests.test_route_auth_inventory import _walk

FORBIDDEN = {"reason": fence.REASON, "detail": sentence_for(fence.REASON, 403)}


@pytest.fixture
def live_key(key_store) -> tuple[dict, str]:
    return key_store.create("script")


def test_key_management_refuses_a_key_and_takes_the_owner(client, owner_jwt, key_store, live_key):
    row, secret = live_key
    for method, path, body in (("POST", "/api/v1/api-keys", {"name": "more"}), ("GET", "/api/v1/api-keys", None),
                               ("DELETE", f"/api/v1/api-keys/{row['id']}", None)):
        r = client.request(method, path, json=body, headers=bearer(secret))
        assert r.status_code == 403 and r.json()["detail"] == FORBIDDEN, (method, path, r.text)
    assert client.get("/api/v1/api-keys", headers=bearer(owner_jwt)).status_code == 200
    assert client.post("/api/v1/api-keys", json={"name": "more"}, headers=bearer(owner_jwt)).status_code == 201
    assert client.delete(f"/api/v1/api-keys/{row['id']}", headers=bearer(owner_jwt)).status_code == 200


def test_auth_routes_refuse_a_key_and_take_the_owner(client, owner_jwt, key_store, live_key):
    _, secret = live_key
    r = client.get("/api/v1/auth/status", headers=bearer(secret))
    assert r.status_code == 403 and r.json()["detail"] == FORBIDDEN, r.text
    assert client.get("/api/v1/auth/status", headers=bearer(owner_jwt)).status_code == 200
    for path, body in (("/api/v1/auth/verify", {"code": "000000"}), ("/api/v1/auth/refresh", {"refresh_token": "x"}),
                       ("/api/v1/auth/logout", {"refresh_token": "x"})):
        r = client.post(path, json=body, headers=bearer(secret))
        assert r.status_code != 200 and "access_token" not in r.text, (path, r.text)


def test_mcp_token_minting_refuses_a_key_and_takes_the_owner(client, owner_jwt, key_store, live_key, monkeypatch, tmp_path):
    from src.core.mcp import token_store

    tokens = token_store.TokenStore(tmp_path)
    monkeypatch.setattr(token_store, "get_store", lambda: tokens)
    _, secret = live_key
    for method, path, body in (("GET", "/api/v1/mcp-admin/tokens", None),
                               ("POST", "/api/v1/mcp-admin/tokens", {"name": "agent", "scope": "read"}),
                               ("DELETE", "/api/v1/mcp-admin/tokens/tok_x", None)):
        r = client.request(method, path, json=body, headers=bearer(secret))
        assert r.status_code == 403 and r.json()["detail"] == FORBIDDEN, (method, path, r.text)
    assert client.get("/api/v1/mcp-admin/tokens", headers=bearer(owner_jwt)).status_code == 200
    assert client.get("/api/v1/mcp-admin", headers=bearer(secret)).status_code == 403


def test_every_fence_prefix_still_matches_a_real_route():
    from src.main import app

    paths = [path for kind, path, _r, _i in _walk(app.routes) if kind == "http"]
    assert len(paths) > 100
    root = Path(__file__).resolve().parents[3]
    for prefix, family in fence.FENCED:
        owner = re.match(r"/api/v1/cplugs/([a-z0-9_-]+)/", prefix)
        if owner and not (root / "src" / "plugins" / owner.group(1)).is_dir():
            continue
        assert any(fence._matches(p, prefix) for p in paths), (prefix, family)
    for pattern, family in fence.FENCED_PATTERNS:
        assert any(pattern.match(p) for p in paths), (pattern.pattern, family)
    written = [path for kind, path, route, _i in _walk(app.routes) if kind == "http" and route.methods - fence.READ_METHODS]
    for pattern, family in fence.FENCED_WRITES:
        owner = re.search(r"/cplugs/(?:\(\?:)?([a-z]+)", pattern.pattern)
        if owner and not (root / "src" / "plugins" / owner.group(1)).is_dir():
            continue
        assert any(pattern.match(p) for p in written), (pattern.pattern, family)


def test_a_key_with_no_request_context_is_refused(key_store, live_key):
    import asyncio

    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    from src.api.auth import require_auth

    _, secret = live_key
    with pytest.raises(HTTPException) as refused:
        asyncio.run(require_auth(HTTPAuthorizationCredentials(scheme="Bearer", credentials=secret)))
    assert refused.value.status_code == 403


@pytest.mark.skipif(not (Path(__file__).resolve().parents[3] / "src" / "plugins" / "reviewboard").is_dir(), reason="the review board plugin folder is deleted: there is no public links route to fence")
def test_public_review_links_refuse_a_key_and_the_owner_is_not_fenced(client, owner_jwt, key_store, live_key):
    _, secret = live_key
    base = "/api/v1/cplugs/reviewboard/public/links"
    for method, path, body in (("POST", base, {"board": "x", "ttl": "1d"}), ("GET", base, None), ("DELETE", f"{base}/abc", None), ("DELETE", f"{base}?all=true", None)):
        r = client.request(method, path, json=body, headers=bearer(secret))
        assert r.status_code == 403 and r.json()["detail"] == FORBIDDEN, (method, path, r.text)
        assert client.request(method, path, json=body, headers=bearer(owner_jwt)).status_code != 403, (method, path)


def test_the_save_freeze_clear_route_is_the_owners_alone(client, owner_jwt, key_store, live_key, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from src.plugins.save import settings_routes
    from src.plugins.save.vault import constants as VK

    (tmp_path / VK.FREEZE_FILE).write_text('{"count": 10}', encoding="utf-8")
    monkeypatch.setattr("src.plugins.host.runtime.host_for", lambda _app: SimpleNamespace(enabled=lambda _id: True, unavailable={}))
    monkeypatch.setattr(settings_routes.RUNTIME, "vault", lambda: SimpleNamespace(root=tmp_path))
    path = "/api/v1/cplugs/save/mass-gone/clear"
    _, secret = live_key
    refused = client.post(path, headers=bearer(secret))
    assert refused.status_code == 403 and refused.json()["detail"] == FORBIDDEN, refused.text
    assert (tmp_path / VK.FREEZE_FILE).is_file()
    assert client.post(path).status_code == 401
    cleared = client.post(path, headers=bearer(owner_jwt))
    assert cleared.status_code == 200 and cleared.json() == {"cleared": True}
    assert not (tmp_path / VK.FREEZE_FILE).exists()


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "/api/v1/config-files/tree?root=user", None),
        ("GET", "/api/v1/config-files/read?root=user&path=settings.json", None),
        ("POST", "/api/v1/config-files/write", {"root": "user", "path": "settings.json", "content": "{}"}),
        ("POST", "/api/v1/config-files/create", {"root": "user", "path": "x.md", "content": ""}),
        ("GET", "/api/v1/files/open", None),
        ("POST", "/api/v1/files/open/path", {"path": "/tmp/x"}),
        ("GET", "/api/v1/phone-link", None),
        ("POST", "/api/v1/computers/invites", {}),
        ("GET", "/api/v1/computers/knocks", None),
        ("POST", "/api/v1/computers/add/preview", {"host": "127.0.0.1"}),
        ("PUT", "/api/v1/computers/peers/inst_1/direction", {"direction": "one_way"}),
        ("GET", "/api/v1/federation/pending-pairs", None),
        ("GET", "/api/v1/federation/grants", None),
        ("POST", "/api/v1/federation/key/rotate", {}),
        ("GET", "/api/v1/pack/relay-approval", None),
        ("GET", "/api/v1/beast-mode", None),
        ("PUT", "/api/v1/mcp-admin/trusted-proxies", {"hosts": []}),
        ("PUT", "/api/v1/mcp-admin/agent-tools", {"enabled": True}),
        ("PUT", "/api/v1/mcp-admin/settings", {"enabled": True}),
        ("PUT", "/api/v1/mcp-admin/channels", {"enabled": True}),
        ("POST", "/api/v1/config/import", {"bundle": {}}),
        ("GET", "/api/v1/sessions/ses_1/spectator-links", None),
        ("POST", "/api/v1/sessions/ses_1/spectator-links", {"ttl_seconds": 3600}),
        ("DELETE", "/api/v1/sessions/ses_1/spectator-links/lnk_1", None),
        ("POST", "/api/v1/sessions/ses_1/stuck/expected", {"item_id": "abc"}),
        ("DELETE", "/api/v1/sessions/ses_1/stuck/expected/abc", None),
        ("PUT", "/api/v1/stuck/allow", {"patterns": ["*"]}),
        ("GET", "/api/v1/stuck/allow", None),
    ],
)
def test_h1_m1_sensitive_routes_refuse_api_key(client, key_store, live_key, method, path, body):
    """H1/M1 (#3415): credential/trust-minting and filesystem routes refuse ``cak_`` API keys with 403."""
    _, secret = live_key
    r = client.request(method, path, json=body, headers=bearer(secret))
    assert r.status_code == 403 and r.json()["detail"] == FORBIDDEN, (method, path, r.status_code, r.text)


def test_h2_cplug_put_activate_runtime_refuses_api_key(client, key_store, live_key, monkeypatch):
    from src.plugins.host import owner_switch

    called = []
    monkeypatch.setattr(owner_switch, "write", lambda *a, **kw: called.append((a, kw)))
    _, secret = live_key
    for flag in (True, False):
        r = client.put(
            "/api/v1/cplugs/taskmanager",
            json={"revision": 0, "activate_runtime": flag},
            headers=bearer(secret),
        )
        assert r.status_code == 403 and r.json()["detail"] == FORBIDDEN, (flag, r.status_code, r.text)
    assert called == []


def test_cplug_put_consent_echo_refuses_api_key(client, key_store, live_key, monkeypatch):
    from src.plugins.host import state as owner_state

    called = []
    monkeypatch.setattr(owner_state, "update", lambda *a, **kw: called.append((a, kw)))
    _, secret = live_key
    consent = {"digest": "d", "body_sha": "b", "grants_sha": "g", "ticks": []}
    for body in ({"revision": 0, "enabled": True, "consent": consent}, {"revision": 0, "consent": consent}):
        r = client.put("/api/v1/cplugs/taskmanager", json=body, headers=bearer(secret))
        assert r.status_code == 403 and r.json()["detail"] == FORBIDDEN, (body, r.status_code, r.text)
    assert called == []


def test_m4_require_peer_forwards_request_so_api_key_works_when_unfenced_and_fails_when_fenced(key_store, live_key, owner_jwt):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from src.api.peer_auth import require_peer

    mini = FastAPI()

    @mini.get("/api/v1/unfenced-peer", dependencies=[Depends(require_peer("sessions"))])
    async def unfenced():
        return {"ok": True}

    @mini.get("/api/v1/federation/grants", dependencies=[Depends(require_peer("sessions"))])
    async def fenced():
        return {"ok": True}

    tc = TestClient(mini)
    _, secret = live_key
    assert tc.get("/api/v1/unfenced-peer", headers=bearer(secret)).status_code == 200
    fenced_resp = tc.get("/api/v1/federation/grants", headers=bearer(secret))
    assert fenced_resp.status_code == 403 and fenced_resp.json()["detail"] == FORBIDDEN
    assert tc.get("/api/v1/federation/grants", headers=bearer(owner_jwt)).status_code == 200
