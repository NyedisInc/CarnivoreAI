
from __future__ import annotations

import ast
import asyncio
import os
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Optional

import jwt
import pyotp
import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_fd_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_fd_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

from fastapi import HTTPException  # noqa: E402
from starlette.requests import Request  # noqa: E402

from src.api import auth, auth_routes, body_limit, door_auth, totp_budget  # noqa: E402
from src.api.request_log import _without_ticket  # noqa: E402
from src.config import settings  # noqa: E402
from src.core import relay_keychain  # noqa: E402
from src.core.api_keys import store as api_key_store  # noqa: E402
from src.core.federation import peer_token  # noqa: E402
from src.core.mcp import token_store  # noqa: E402
from tests.test_route_auth_inventory import _walk  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SECRET = pyotp.random_base32()
MiB = 1024 * 1024


class Clock:

    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def door(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    clock, alerts = Clock(), []
    monkeypatch.setattr(totp_budget, "budget", totp_budget.WrongCodeBudget(clock=clock))
    monkeypatch.setattr(totp_budget, "raise_guessing_alert", lambda: alerts.append(1))
    monkeypatch.setattr(type(settings), "load_auth_config", lambda _self: SimpleNamespace(totp_secret=SECRET))
    auth_routes._totp_seen_cache.clear()
    yield SimpleNamespace(clock=clock, alerts=alerts)
    auth_routes._totp_seen_cache.clear()


def good_code() -> str:
    return pyotp.TOTP(SECRET).now()


def wrong_code() -> str:
    totp = pyotp.TOTP(SECRET)
    return next(c for c in (f"{n:06d}" for n in range(100)) if not totp.verify(c, valid_window=2))


def check(code: str, local: bool = False) -> int:
    try:
        asyncio.run(auth_routes.check_totp_code(code, local=local))
    except HTTPException as exc:
        return exc.status_code
    return 200


def test_network_guessing_is_paused_for_everyone_but_this_computer(door: SimpleNamespace) -> None:
    wrong = wrong_code()
    assert [check(wrong) for _ in range(totp_budget.FREE_WRONG)] == [401] * totp_budget.FREE_WRONG
    assert door.alerts == [1]
    assert check(good_code()) == 429
    assert check(wrong, local=True) == 401
    assert check(good_code(), local=True) == 200
    door.clock.now += totp_budget.PAUSES_S[0]
    assert check(wrong) == 401
    assert totp_budget.budget.wait_s() == totp_budget.PAUSES_S[1]
    assert door.alerts == [1]


def test_this_computer_is_never_counted(door: SimpleNamespace) -> None:
    wrong = wrong_code()
    for _ in range(totp_budget.FREE_WRONG * 2):
        assert check(wrong, local=True) == 401
    assert check(good_code()) == 200 and door.alerts == []


def test_a_day_of_the_fastest_guessing_stays_under_the_stated_odds() -> None:
    clock = Clock()
    budget = totp_budget.WrongCodeBudget(clock=clock)
    start, checks = clock.now, 0
    while clock.now - start < 86400:
        budget.wrong()
        checks += 1
        clock.now += budget.wait_s()
    assert checks <= 743 and checks * 3 / 1_000_000 < 0.003


def request_from(client: str, host: str, **headers: str) -> Request:
    raw = [(b"host", host.encode())] + [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "POST", "path": "/api/v1/auth/verify", "query_string": b"", "headers": raw,
                    "client": (client, 50000), "server": ("127.0.0.1", settings.port), "app": SimpleNamespace(state=SimpleNamespace())})


def test_sign_in_route_counts_the_network_and_not_this_computer(door: SimpleNamespace) -> None:
    lan = request_from("198.51.100.50", f"198.51.100.2:{settings.port}")
    here = request_from("127.0.0.1", f"localhost:{settings.port}")
    proxied = request_from("127.0.0.1", f"localhost:{settings.port}", x_forwarded_for="203.0.113.9")

    def redeem(request: Request) -> int:
        try:
            asyncio.run(auth_routes.redeem_totp_code(request, wrong_code()))
        except HTTPException as exc:
            return exc.status_code
        return 200

    for _ in range(totp_budget.FREE_WRONG):
        assert redeem(lan) == 401
    assert redeem(lan) == 429 and redeem(proxied) == 429
    assert redeem(here) == 401


def test_the_unix_socket_door_still_signs_in_during_an_attack(door: SimpleNamespace) -> None:
    for _ in range(totp_budget.FREE_WRONG):
        check(wrong_code())
    assert asyncio.run(door_auth.door_totp_ok(good_code())) is True


@pytest.mark.parametrize("peer,trusted,key", [
    ("198.51.100.66", [], "198.51.100.66"),
    ("127.0.0.1", [], "203.0.113.7"),
    ("::ffff:127.0.0.1", [], "203.0.113.7"),
    ("10.0.0.5", ["10.0.0.5"], "203.0.113.7"),
])
def test_forwarded_address_counts_only_from_a_trusted_peer(monkeypatch: pytest.MonkeyPatch, peer: str, trusted: list, key: str) -> None:
    cfg = SimpleNamespace(auth_rate_limits=SimpleNamespace(trust_proxy_headers=True), mcp=SimpleNamespace(trusted_proxy_hosts=trusted))
    monkeypatch.setattr(type(settings), "load_auth_config", lambda _self: cfg)
    request = request_from(peer, "carnivore.example", x_forwarded_for="6.6.6.6, 203.0.113.7")
    assert auth._rate_limit_key(request) == key


def drive(target: Any, path: str, chunks: list[bytes], headers: Optional[dict] = None, **extra: Any) -> tuple[int, int]:
    sent, pulled = [], [0]

    async def receive() -> dict:
        i = pulled[0]
        if i >= len(chunks):
            return {"type": "http.disconnect"}
        pulled[0] += 1
        return {"type": "http.request", "body": chunks[i], "more_body": i + 1 < len(chunks)}

    async def send(message: dict) -> None:
        sent.append(message)

    raw = [(k.lower().encode(), v.encode()) for k, v in {"host": f"localhost:{settings.port}", **(headers or {})}.items()]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http", "path": path,
             "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": raw, "client": ("198.51.100.66", 50000),
             "server": ("127.0.0.1", settings.port), **extra}
    asyncio.run(target(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start"), pulled[0]


def test_an_anonymous_flood_is_cut_off_while_it_arrives() -> None:
    from src.main import app

    chunk = b" " * 16 * 1024
    status, pulled = drive(app, "/api/v1/auth/verify", [chunk] * 4000, {"content-type": "application/json"})
    assert status == 413 and pulled == 5
    declared = drive(app, "/api/v1/auth/verify", [chunk], {"content-length": str(MiB)})
    assert declared == (413, 0)


def echo_size() -> Any:
    seen: list[int] = []

    async def app(scope: dict, receive: Any, send: Any) -> None:
        total = 0
        async for part in Request(scope, receive).stream():
            total += len(part)
        seen.append(total)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    return body_limit.BodyLimitMiddleware(app), seen


def test_big_legitimate_bodies_still_arrive_whole() -> None:
    app, seen = echo_size()
    chunk, auth_header = b"x" * MiB, {"authorization": f"Bearer {auth.create_access_token()[0]}"}
    cap = settings.load_auth_config().uploads.max_file_size_mb
    assert drive(app, "/api/v1/sessions/upload-file", [chunk] * cap, auth_header)[0] == 200
    assert drive(app, "/api/v1/cplugs/crate/folders/primary/crates/upload", [chunk] * 70, auth_header)[0] == 200
    assert drive(app, "/api/v1/federation/pack/blobs/abc", [chunk], {}, mesh_peer="peer-1")[0] == 200
    assert drive(app, "/api/v1/cplugs/x/webhook/y", [b"x" * 256 * 1024])[0] == 200
    assert seen == [cap * MiB, 70 * MiB, MiB, 256 * 1024]
    assert drive(app, "/api/v1/sessions/create", [chunk] * 9, auth_header)[0] == 413
    assert drive(app, "/api/v1/cplugs/crate/folders/primary/crates/upload", [chunk])[0] == 413


@pytest.mark.parametrize("headers,status", [
    ({"authorization": "x"}, 413),
    ({"authorization": "Basic dXNlcjpwYXNz"}, 413),
    ({"x-carnivore-cap": "x"}, 413),
    ({"authorization": "Bearer x"}, 401),
    ({"authorization": "Bearer cak_made_up"}, 401),
    ({"authorization": "Bearer cmcp_made_up"}, 401),
    ({"authorization": "Bearer x", "x-carnivore-session": "ses_none"}, 401),
])
def test_a_made_up_credential_gets_the_strangers_limit(headers: dict, status: int) -> None:
    app, seen = echo_size()
    chunk = b"x" * (16 * 1024)
    for path in ("/api/v1/auth/verify", "/api/v1/cplugs/reviewboard/boards", "/api/v1/sessions/upload-file"):
        assert drive(app, path, [chunk] * 64, headers) == (status, 5), path
        assert drive(app, path, [chunk], {**headers, "content-length": str(MiB)}) == (status, 0), path
    assert seen == []


def test_every_credential_this_server_issues_gets_the_bigger_limit() -> None:
    expired = jwt.encode({"typ": "access", "exp": 1}, settings.load_auth_config().jwt_secret, algorithm="HS256")
    refresh = auth.create_refresh_token()[0]
    api_key = api_key_store.get_store().create("front door test")[1]
    mcp_token = token_store.get_store().mint("front door test", "write")[1]
    peer = peer_token.mint(SimpleNamespace(grant_id="g"), "iid")[0]
    hooks = SimpleNamespace(verify=lambda sid, token: (sid, token) == ("ses_a", "hook-secret"))
    server = SimpleNamespace(state=SimpleNamespace(session_manager=SimpleNamespace(hook_tokens=hooks)))
    app, seen = echo_size()
    chunk = b"x" * MiB
    for token in (expired, api_key, mcp_token, peer):
        assert drive(app, "/api/v1/sessions/create", [chunk] * 2, {"authorization": f"Bearer {token}"})[0] == 200
    hook_headers = {"authorization": "Bearer hook-secret", "x-carnivore-session": "ses_a"}
    assert drive(app, "/mcp", [chunk] * 2, hook_headers, app=server)[0] == 200
    assert drive(app, "/api/v1/sessions/create", [chunk], {"authorization": f"Bearer {refresh}"})[0] == 401
    assert seen == [2 * MiB] * 5


def test_another_computers_tool_calls_and_move_plans_fit() -> None:
    app, seen = echo_size()
    chunk = b"x" * MiB
    for path in ("/api/v1/federation/swarm/proxy", "/api/v1/federation/pack/migrate/prepare"):
        assert drive(app, path, [chunk] * 9, {}, mesh_peer="peer-1")[0] == 200, path
    assert body_limit.large_limit("/api/v1/federation/swarm/proxy") == body_limit.large_limit("/mcp")
    assert seen == [9 * MiB] * 2


def test_every_big_route_is_a_real_route_and_allows_its_own_cap() -> None:
    from src.core.mcp.protocol import max_read_bytes
    from src.api.ai_invoke_routes import MAX_AUDIO_BYTES
    from src.main import app
    from src.plugins.reviewboard import attachments, routes_scratch

    paths = [re.sub(r"\{[^}]+\}", "x", path) for kind, path, route, _ in _walk(app.routes)
             if kind == "http" and route.methods & {"POST", "PUT"}]
    paths.append("/mcp")
    assert len(paths) > 300
    for pattern, _ in body_limit._LARGE:
        assert any(pattern.fullmatch(p) for p in paths), pattern.pattern
    for path, cap in (("/api/v1/ai/transcribe", MAX_AUDIO_BYTES),
                      ("/api/v1/cplugs/reviewboard/scratch", routes_scratch.MAX_REQUEST_BYTES),
                      ("/api/v1/cplugs/reviewboard/boards/x/attachments", attachments.MAX_BODY_BYTES),
                      ("/mcp", max_read_bytes())):
        assert body_limit.large_limit(path)[1] > cap, path
    uploads = [p for p in paths if re.search(r"upload|(?:/items/x|/inbox)/files$|/image$", p)]
    assert uploads and all(body_limit.large_limit(p)[0] for p in uploads), [p for p in uploads if not body_limit.large_limit(p)[0]]


def test_no_uvicorn_access_log_and_no_ticket_in_the_request_log() -> None:
    calls = [n for n in ast.walk(ast.parse((ROOT / "src/main.py").read_text()))
             if isinstance(n, ast.Call) and ast.unparse(n.func) in ("uvicorn.run", "uvicorn.Config")]
    assert len(calls) == 2
    for call in calls:
        assert any(k.arg == "access_log" and getattr(k.value, "value", None) is False for k in call.keywords)
    assert _without_ticket({"path_params": {"ticket": "s3cr3t"}}, "/a/stream/s3cr3t") == "/a/stream/{ticket}"
    assert _without_ticket({}, "/a/b") == "/a/b"


def test_uninstall_removes_every_keychain_item_the_app_can_make() -> None:
    line = re.search(r'^KEYCHAIN_SERVICES="([^"]+)"', (ROOT / "uninstall.sh").read_text(), re.M)
    assert line and relay_keychain._PRODUCTION_SERVICES <= set(line.group(1).split())


def test_a_read_token_cannot_subscribe_or_be_delivered_to(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.mcp import computers_tools
    from src.core.mcp.events import dispatcher, rpc

    rows = [{"id": "r", "scope": "read"}, {"id": "w", "scope": "write"}]
    monkeypatch.setattr(dispatcher.token_store, "get_store", lambda: SimpleNamespace(refused=False, list=lambda: rows))
    assert not dispatcher.default_principal_active(f"{dispatcher.TOKEN_ID_PREFIX}r")
    assert dispatcher.default_principal_active(f"{dispatcher.TOKEN_ID_PREFIX}w")
    monkeypatch.setattr(rpc, "principal_id_for", lambda _c: "mcp-token:r")
    reader = SimpleNamespace(scope="read", token_name="reader", tmux_name=None)
    on = SimpleNamespace(_enabled_check=lambda: True, _principal_active=lambda _p: True)
    answer = asyncio.run(rpc.handle_event_rpc(1, "events/subscribe", {}, reader, dispatcher=on))
    assert "write token" in answer["error"]["message"]
    assert "computer_add_preview" in computers_tools.WRITE_TOOLS and "computer_add_preview" not in computers_tools.READ_TOOLS
    assert "computer_add_preview" in computers_tools.UNGATED_WRITES
