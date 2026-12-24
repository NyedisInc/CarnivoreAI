from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pyotp
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.api import auth as auth_mod
from src.api import auth_routes, phone_link_routes, ws_credential
from src.core.phone_link.gate import COOKIE_NAME
from src.core.phone_link.manager import PhoneLinkManager
from src.core.refresh_rotation import signed_out
from src.core.refresh_store import RefreshStore
from src.config.relay import RelayConfig
from src.core.web_push.sender import PushSender

SECRET = pyotp.random_base32()
HOST = "abcdefghijklmnopqrstuvwxyz.link.carnivore.ai"
PHONE = "x-test-phone"


class Manager(PhoneLinkManager):

    async def _start(self) -> None:
        pass

    async def _stop(self) -> None:
        pass


@pytest.fixture
def rig(tmp_path, monkeypatch):
    from src.config import settings

    config = SimpleNamespace(
        totp_secret=SECRET, jwt_secret="sign-out-test-secret-0123456789abcdef", access_token_ttl_seconds=900,
        refresh_token_ttl_seconds=604800, refresh_grace_seconds=10,
        auth_rate_limits=SimpleNamespace(totp_verify_per_minute=1000, totp_verify_per_hour=10000, trust_proxy_headers=False),
    )
    monkeypatch.setattr(type(settings), "load_auth_config", lambda self=None: config)
    monkeypatch.setattr(auth_routes, "_totp_paired_sentinel_path", lambda: tmp_path / ".totp_paired")
    auth_mod.limiter.reset()
    heard: list = []

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = RefreshStore(str(tmp_path / "refresh.db"))
        await store.init()
        store.on_family_dead = heard.extend
        app.state.refresh_store = store
        yield
        await store.close()

    app = FastAPI(lifespan=lifespan)
    app.state.limiter = auth_mod.limiter
    app.include_router(auth_routes.router, prefix="/api/v1")
    app.include_router(phone_link_routes.router, prefix="/api/v1")
    app.include_router(phone_link_routes.pair_router)

    @app.websocket("/ws/owner")
    async def owner(websocket: WebSocket) -> None:
        """An owner socket behind the real handshake, echoing what it reads."""
        if not await ws_credential.handshake(websocket):
            return
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            await websocket.send_text(message["text"])

    manager = Manager(app=app, config=RelayConfig(), state_dir=tmp_path, db_path=tmp_path / "c.db", version="1.0.0")
    manager.hostname = HOST
    app.state.phone_link = manager
    app.state.web_push_sender = PushSender(tmp_path, tmp_path / "config.json")

    async def gate(scope, receive, send, inner=app):
        phone = dict(scope.get("headers", ())).get(PHONE.encode())
        if phone:
            scope["via_link"], scope["link_host"], scope["client"] = True, HOST, ("203.0.113.9", 5000)
            if phone != b"public":
                scope["link_device"] = phone.decode()
        await inner(scope, receive, send)

    async def shell(scope, receive, send):
        await (app if scope["type"] == "lifespan" else gate)(scope, receive, send)

    with TestClient(shell, base_url="https://testserver") as client:
        yield SimpleNamespace(app=app, client=client, manager=manager, heard=heard, db=tmp_path / "refresh.db")
    manager.pairing.close()
    auth_mod._totp_seen_cache.clear()


def _bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _sign_in(rig, headers: dict | None = None) -> dict:
    auth_mod._totp_seen_cache.clear()
    r = rig.client.post("/api/v1/auth/verify", json={"code": pyotp.TOTP(SECRET).now()}, headers=headers or {})
    assert r.status_code == 200, r.text
    return r.json()


def _refresh(rig, tokens: dict, headers: dict | None = None):
    return rig.client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}, headers=headers or {})


def _status(rig, tokens: dict) -> int:
    return rig.client.get("/api/v1/auth/status", headers=_bearer(tokens)).status_code


def _assert_dead(rig, tokens: dict) -> None:
    assert _status(rig, tokens) == 401
    assert _refresh(rig, tokens).status_code == 401


def _new_phone(rig) -> str:
    with rig.manager.pairing._lock:
        return rig.manager.pairing._mint("old phone", "browser", HOST)[1]


def _pair(rig) -> tuple[dict, str]:
    rig.client.portal.call(rig.manager.set_enabled, True)
    window = rig.client.portal.call(rig.manager.pairing.open_window)
    public = {PHONE: "public"}
    scan = rig.client.post("/pair/claim", json={"secret": window.secret, "label": "iphone"}, headers=public)
    assert scan.status_code == 200, scan.text
    auth_mod._totp_seen_cache.clear()
    done = rig.client.post("/pair/verify", json={"code": pyotp.TOTP(SECRET).now()},
                           headers={**public, "cookie": scan.headers["set-cookie"].split(";")[0]})
    assert done.status_code == 200, done.text
    assert COOKIE_NAME in done.headers["set-cookie"]
    rig.client.cookies.clear()
    return done.json(), rig.manager.pairing.devices()[0].id


def _remove(rig, device_id: str, owner: dict) -> None:
    r = rig.client.delete(f"/api/v1/phone-link/devices/{device_id}", headers=_bearer(owner))
    assert r.status_code == 200, r.text


def test_a_removed_phone_keeps_nothing_on_the_direct_port(rig):
    desktop = _sign_in(rig)
    phone, device = _pair(rig)
    rotated = _refresh(rig, phone)
    assert rotated.status_code == 200 and _status(rig, rotated.json()) == 200
    _remove(rig, device, desktop)
    _assert_dead(rig, rotated.json())
    assert _status(rig, phone) == 401
    assert _status(rig, desktop) == 200 and _refresh(rig, desktop).status_code == 200


def test_a_phone_paired_earlier_is_tied_at_its_next_refresh_over_the_link(rig):
    desktop, phone, device = _sign_in(rig), _sign_in(rig), _new_phone(rig)
    fresh = _refresh(rig, phone, {PHONE: device}).json()
    _remove(rig, device, desktop)
    _assert_dead(rig, fresh)
    assert _status(rig, desktop) == 200


def test_an_authenticator_sign_in_over_the_link_is_tied_to_the_phone(rig):
    desktop, device = _sign_in(rig), _new_phone(rig)
    later = _sign_in(rig, {PHONE: device})
    _remove(rig, device, desktop)
    _assert_dead(rig, later)


def test_every_path_that_removes_a_phone_ends_its_sign_ins(rig):
    device = _new_phone(rig)
    phone = _sign_in(rig, {PHONE: device})

    async def remove_and_settle() -> None:
        rig.manager.pairing.revoke(device)
        await asyncio.gather(*rig.manager._sign_outs)

    rig.client.portal.call(remove_and_settle)
    _assert_dead(rig, phone)


def test_a_request_in_flight_cannot_tie_a_live_sign_in_to_a_removed_phone(rig):
    desktop, phone, device = _sign_in(rig), _sign_in(rig), _new_phone(rig)
    _remove(rig, device, desktop)
    assert _refresh(rig, phone, {PHONE: device}).status_code == 401
    assert _status(rig, phone) == 401


def test_a_remove_that_cannot_end_the_sign_ins_says_so_and_keeps_the_phone(rig, monkeypatch):
    desktop, device = _sign_in(rig), _new_phone(rig)

    async def broken(_device: str) -> int:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(rig.app.state.refresh_store, "revoke_device", broken)
    r = rig.client.delete(f"/api/v1/phone-link/devices/{device}", headers=_bearer(desktop))
    assert r.status_code == 503 and "try again" in r.json()["detail"]
    assert [d.id for d in rig.manager.pairing.devices()] == [device]


def test_logout_ends_a_copy_someone_else_rotated_first(rig):
    owner, other = _sign_in(rig), _sign_in(rig)
    thief = _refresh(rig, owner).json()
    r = rig.client.post("/api/v1/auth/logout", json={"refresh_token": owner["refresh_token"]})
    assert r.status_code == 200
    _assert_dead(rig, thief)
    assert _status(rig, owner) == 401
    assert _status(rig, other) == 200 and _refresh(rig, other).status_code == 200
    assert rig.heard, "the catalog listener still hears a dead sign-in"


def test_a_restart_keeps_sign_ins_and_sign_outs(rig):
    kept, gone, half = _sign_in(rig), _sign_in(rig), _sign_in(rig)
    rig.client.post("/api/v1/auth/logout", json={"refresh_token": gone["refresh_token"]})
    newer = _refresh(rig, half).json()
    with sqlite3.connect(rig.db) as db:
        jti = auth_mod.decode_refresh_token(half["refresh_token"])["jti"]
        db.execute("UPDATE refresh_tokens SET revoked = 1 WHERE jti = ?", (jti,))
    signed_out._dead.clear()

    async def restart() -> None:
        await rig.app.state.refresh_store.close()
        rig.app.state.refresh_store = RefreshStore(str(rig.db))
        await rig.app.state.refresh_store.init()

    rig.client.portal.call(restart)
    assert _status(rig, kept) == 200 and _refresh(rig, kept).status_code == 200
    _assert_dead(rig, gone)
    _assert_dead(rig, newer)


def _open(rig, tokens: dict):
    return rig.client.websocket_connect("/ws/owner", subprotocols=["cloude.jwt.v1", tokens["access_token"]])


def _echo(socket, text: str) -> str:
    socket.send_text(text)
    return socket.receive_text()


def test_open_owner_sockets_close_when_their_sign_in_ends(rig):
    owner, other = _sign_in(rig), _sign_in(rig)
    with _open(rig, owner) as first, _open(rig, owner) as second, _open(rig, other) as theirs:
        assert _echo(first, "a") == "a" and _echo(second, "b") == "b" and _echo(theirs, "c") == "c"
        rotated = _refresh(rig, owner).json()
        assert _echo(first, "still") == "still"
        rig.client.post("/api/v1/auth/logout", json={"refresh_token": rotated["refresh_token"]})
        for socket in (first, second):
            with pytest.raises(WebSocketDisconnect) as closed:
                _echo(socket, "typed after sign out")
            assert closed.value.code == signed_out.CLOSE_CODE
        assert _echo(theirs, "d") == "d"
    with pytest.raises(WebSocketDisconnect):
        with _open(rig, owner):
            pass


def test_nothing_is_read_from_a_signed_out_socket_that_ignores_the_close():

    async def run() -> dict:
        async def receive() -> dict:
            return {"type": "websocket.receive", "text": "rm -rf"}

        class Socket:
            _receive = staticmethod(receive)

            async def close(self, code: int, reason: str) -> None:
                pass

        socket, family = Socket(), f"family-{time.monotonic_ns()}"
        signed_out.watch(socket, family)
        assert (await socket._receive())["type"] == "websocket.receive"
        signed_out.mark([family])
        return await socket._receive()

    assert asyncio.run(run())["type"] == "websocket.disconnect"
