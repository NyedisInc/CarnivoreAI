
from __future__ import annotations

import base64
import json
import os
import stat
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.mcp_routes import router as mcp_router
from src.core.mcp import events as mcp_events
from src.core.mcp import protocol, token_store
from src.core.mcp.caller import AgentCaller
from src.core.mcp.events.catalog import (
    EVENT_AGENT_FINISHED,
    EVENT_AGENT_MESSAGE,
    EVENT_APPROVAL_REQUIRED,
)
from src.core.mcp.events.dispatcher import EventDispatcher
from src.core.mcp.events.rpc import CALLBACK_ENDPOINT_ERROR, UNAUTHORIZED_FILTER, handle_event_rpc
from src.core.mcp.events.signing import SigningError, decode_secret, verify_signature
from src.core.mcp.events.store import SubscriptionStore, derive_subscription_id
from src.core.mcp.events.transport import (
    CallbackError,
    HttpResult,
    is_public_callback_ip,
    post_validated,
    validate_callback_url,
)
from src.core.notifications.contracts import NotifyEvent


def _make_secret(byte_len: int = 32, seed: int = 1) -> str:
    raw = bytes([(seed + i) % 256 for i in range(byte_len)])
    return "whsec_" + base64.b64encode(raw).decode("ascii")


class FakeClock:

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class MockCallbackServer:

    def __init__(self, secrets_by_url: dict[str, list[str]]) -> None:
        self.secrets_by_url = secrets_by_url
        self.requests: list[dict[str, Any]] = []
        self.planned_statuses: list[int | Exception] = []
        self.bad_challenge: bool = False

    async def transport(self, url: str, body: bytes, headers: dict[str, str], timeout: float) -> HttpResult:
        validate_callback_url(url)
        payload = json.loads(body.decode("utf-8"))
        rec = {
            "url": url,
            "body": body,
            "payload": payload,
            "headers": dict(headers),
            "timeout": timeout,
        }
        self.requests.append(rec)

        if payload.get("type") == "verification":
            if self.planned_statuses:
                step = self.planned_statuses.pop(0)
                if isinstance(step, Exception):
                    raise step
                return HttpResult(status=step, body=b"{}", headers={})
            secret_list = self.secrets_by_url.get(url, [])
            ok_sig = verify_signature(
                webhook_id=headers["webhook-id"],
                timestamp=headers["webhook-timestamp"],
                body=body,
                signature_header=headers["webhook-signature"],
                secrets_list=secret_list,
                now=float(headers["webhook-timestamp"]),
            )
            if not ok_sig:
                return HttpResult(status=401, body=b'{"error":"bad signature"}', headers={})
            echo = "wrong-challenge" if self.bad_challenge else payload["challenge"]
            return HttpResult(
                status=200,
                body=json.dumps({"challenge": echo}).encode("utf-8"),
                headers={"content-type": "application/json"},
            )

        if self.planned_statuses:
            step = self.planned_statuses.pop(0)
            if isinstance(step, Exception):
                raise step
            return HttpResult(status=step, body=b"{}", headers={})

        return HttpResult(status=200, body=b'{"ok":true}', headers={"content-type": "application/json"})


def _external_caller(token_id: str = "tok_aaa111", name: str = "chatgpt-work", scope: str = "write") -> AgentCaller:
    ident = f"mcp-token:{token_id}"
    return AgentCaller(
        session_id=ident,
        tmux_name=ident,
        current_session_id=ident,
        token_name=name,
        scope=scope,
    )


def test_default_off_keeps_protocol_dark_and_channels_safe(monkeypatch):
    monkeypatch.setattr(mcp_events, "is_events_enabled", lambda: False)
    caps = protocol.server_capabilities(False)
    assert "events" not in caps
    assert "2026-07-28" not in protocol.SUPPORTED_VERSIONS

    caller = _external_caller()
    disp = EventDispatcher(enabled_check=lambda: False)
    import asyncio

    reply = asyncio.run(handle_event_rpc(1, "events/list", {}, caller, dispatcher=disp))
    assert reply["error"]["code"] == -32601


def test_secret_validation_bounds():
    assert len(decode_secret(_make_secret(24))) == 24
    assert len(decode_secret(_make_secret(32))) == 32
    assert len(decode_secret(_make_secret(64))) == 64

    for bad in (
        "plain_secret_no_prefix",
        "whsec_not!base64!!",
        _make_secret(23),
        _make_secret(65),
        "whsec_",
        "",
        12345,
    ):
        with pytest.raises(SigningError):
            decode_secret(bad)


@pytest.mark.parametrize(
    "bad_url,expected_reason",
    [
        ("http://hooks.example.com/cb", "invalid_url"),
        ("https://user:pass@hooks.example.com/cb", "invalid_url"),
        ("https://hooks.example.com/cb#frag", "invalid_url"),
        ("https://localhost/cb", "blocked_address"),
        ("https://nas.local/cb", "blocked_address"),
        ("https://127.0.0.1/cb", "blocked_address"),
        ("https://10.0.0.5/cb", "blocked_address"),
        ("https://100.64.0.1/cb", "blocked_address"),
        ("https://169.254.169.254/latest/meta-data", "blocked_address"),
        ("https://192.0.2.1/cb", "blocked_address"),
        ("https://[::1]/cb", "blocked_address"),
        ("https://[fc00::1]/cb", "blocked_address"),
        ("https://[::ffff:127.0.0.1]/cb", "blocked_address"),
        ("https://[2001:db8::1]/cb", "blocked_address"),
    ],
)
def test_ssrf_and_url_policy_rejects_non_public_targets(bad_url: str, expected_reason: str):
    with pytest.raises(CallbackError) as exc_info:
        validate_callback_url(bad_url)
    assert exc_info.value.reason == expected_reason


@pytest.mark.asyncio
async def test_dns_rebinding_private_resolution_is_blocked():
    async def evil_resolver(_host: str, _port: int) -> list[str]:
        return ["100.64.0.2"]

    with pytest.raises(CallbackError) as exc_info:
        await post_validated(
            "https://rebind.example.com/hook",
            b"{}",
            {"Content-Type": "application/json"},
            resolver=evil_resolver,
        )
    assert exc_info.value.reason == "blocked_address"
    assert is_public_callback_ip("1.1.1.1") is True
    assert is_public_callback_ip("100.64.0.1") is False
    assert is_public_callback_ip("2001:db8::1") is False


@pytest.mark.asyncio
async def test_dual_stack_vetted_ip_fallback(monkeypatch):
    from src.core.notifications import http as guarded_http

    resolve_calls = 0
    tried_ips: list[str] = []

    async def dual_resolver(_host: str, _port: int) -> list[str]:
        nonlocal resolve_calls
        resolve_calls += 1
        return ["2606:4700:4700::1111", "1.1.1.1"]

    async def fake_send(_method, _u, pinned_ip, *_rest):
        tried_ips.append(pinned_ip)
        if pinned_ip == "2606:4700:4700::1111":
            raise guarded_http.GuardNetworkError("connecterror")
        return guarded_http.GuardResponse(200, {}, b'{"ok":true}', False)

    monkeypatch.setattr(guarded_http, "_send", fake_send)
    res = await post_validated(
        "https://dualstack.example.com/hook",
        b"{}",
        {"Content-Type": "application/json"},
        resolver=dual_resolver,
    )
    assert res.status == 200
    assert resolve_calls == 1
    assert tried_ips == ["2606:4700:4700::1111", "1.1.1.1"]


@pytest.mark.asyncio
async def test_subscribe_verify_persist_rotate_and_unsubscribe(tmp_path: Path):
    clock = FakeClock()
    store = SubscriptionStore(tmp_path, clock=clock)
    url = "https://callbacks.example.com/mcp/events"
    secret1 = _make_secret(32, seed=10)
    secret2 = _make_secret(32, seed=99)
    receiver = MockCallbackServer({url: [secret1]})
    disp = EventDispatcher(
        store_getter=lambda: store,
        transport=receiver.transport,
        enabled_check=lambda: True,
        principal_active=lambda _pid: True,
        retry_delays=(0.01, 0.01),
        clock=clock,
        sleep=lambda _s: _noop_async(),
    )
    caller = _external_caller("tok_alpha", "chatgpt-work")

    listed = await handle_event_rpc(1, "events/list", {}, caller, dispatcher=disp)
    names = [e["name"] for e in listed["result"]["events"]]
    assert names == [EVENT_AGENT_MESSAGE, EVENT_AGENT_FINISHED, EVENT_APPROVAL_REQUIRED]
    for ev in listed["result"]["events"]:
        assert ev["delivery"] == ["webhook"]
        assert "inputSchema" in ev and "payloadSchema" in ev

    sub_res = await handle_event_rpc(
        2,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"project": "Carnivore.ai", "session_id": "ses_1"},
            "delivery": {"mode": "webhook", "url": url, "secret": secret1},
            "ttlMs": None,
            "cursor": None,
        },
        caller,
        dispatcher=disp,
    )
    assert "result" in sub_res
    sub_id = sub_res["result"]["id"]
    assert sub_id.startswith("sub_")
    assert sub_res["result"]["refreshBefore"].endswith("Z")
    assert len(receiver.requests) == 1
    assert receiver.requests[0]["payload"]["type"] == "verification"
    assert receiver.requests[0]["headers"]["X-MCP-Subscription-Id"] == sub_id
    mode = stat.S_IMODE(os.stat(store.db_path).st_mode)
    assert mode == 0o600

    sub_res2 = await handle_event_rpc(
        3,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"session_id": "ses_1", "project": "Carnivore.ai"},
            "delivery": {"mode": "webhook", "url": url, "secret": secret1},
        },
        caller,
        dispatcher=disp,
    )
    assert sub_res2["result"]["id"] == sub_id
    assert len(receiver.requests) == 1

    reloaded = SubscriptionStore(tmp_path, clock=clock)
    assert reloaded.get(sub_id) is not None

    receiver.secrets_by_url[url] = [secret2]
    rot_res = await handle_event_rpc(
        4,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"project": "Carnivore.ai", "session_id": "ses_1"},
            "delivery": {"mode": "webhook", "url": url, "secret": secret2},
        },
        caller,
        dispatcher=disp,
    )
    assert rot_res["result"]["id"] == sub_id
    assert len(receiver.requests) == 2

    stored_evt = store.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={
            "session_id": "ses_1",
            "session_name": "Cv-Test",
            "project": "Carnivore.ai",
            "status": "finished",
            "summary": "turn complete",
        },
        event_id="evt_rot_1",
        correlation_id="job_rot_1",
    )
    outcomes = await disp.dispatch_stored(stored_evt)
    assert len(outcomes) == 1 and outcomes[0].status == "remote_accepted"
    ledger = store.get_delivery(sub_id, "evt_rot_1")
    assert ledger is not None
    assert ledger["status"] == "remote_accepted"
    assert ledger["http_status"] == 200
    assert ledger["correlation_id"] == "job_rot_1"
    delivery_req = receiver.requests[-1]
    sig_header = delivery_req["headers"]["webhook-signature"]
    assert len(sig_header.split()) == 2
    assert verify_signature(
        webhook_id="evt_rot_1",
        timestamp=delivery_req["headers"]["webhook-timestamp"],
        body=delivery_req["body"],
        signature_header=sig_header,
        secrets_list=[secret1],
        now=clock.now,
    )
    assert verify_signature(
        webhook_id="evt_rot_1",
        timestamp=delivery_req["headers"]["webhook-timestamp"],
        body=delivery_req["body"],
        signature_header=sig_header,
        secrets_list=[secret2],
        now=clock.now,
    )

    other_caller = _external_caller("tok_beta", "other-client")
    await handle_event_rpc(
        5,
        "events/unsubscribe",
        {"id": sub_id},
        other_caller,
        dispatcher=disp,
    )
    assert store.get(sub_id) is not None

    unsub = await handle_event_rpc(
        6,
        "events/unsubscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"session_id": "ses_1", "project": "Carnivore.ai"},
            "delivery": {"mode": "webhook", "url": url},
        },
        caller,
        dispatcher=disp,
    )
    assert unsub["result"] == {}
    assert store.get(sub_id) is None
    unsub2 = await handle_event_rpc(
        7,
        "events/unsubscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"session_id": "ses_1", "project": "Carnivore.ai"},
            "delivery": {"mode": "webhook", "url": url},
        },
        caller,
        dispatcher=disp,
    )
    assert unsub2["result"] == {}


@pytest.mark.asyncio
async def test_callback_verification_failure_and_redirect_return_32015(tmp_path: Path):
    store = SubscriptionStore(tmp_path)
    url = "https://callbacks.example.com/bad"
    secret = _make_secret(32, seed=3)
    receiver = MockCallbackServer({url: [secret]})
    receiver.bad_challenge = True
    disp = EventDispatcher(
        store_getter=lambda: store,
        transport=receiver.transport,
        enabled_check=lambda: True,
        principal_active=lambda _pid: True,
    )
    caller = _external_caller()

    res = await handle_event_rpc(
        1,
        "events/subscribe",
        {
            "name": EVENT_AGENT_MESSAGE,
            "arguments": {},
            "delivery": {"mode": "webhook", "url": url, "secret": secret},
        },
        caller,
        dispatcher=disp,
    )
    assert res["error"]["code"] == CALLBACK_ENDPOINT_ERROR
    assert res["error"]["data"]["reason"] == "challenge_failed"
    assert store.list_active() == []

    receiver.bad_challenge = False
    receiver.planned_statuses = [302]
    res2 = await handle_event_rpc(
        2,
        "events/subscribe",
        {
            "name": EVENT_AGENT_MESSAGE,
            "arguments": {},
            "delivery": {"mode": "webhook", "url": url, "secret": secret},
        },
        caller,
        dispatcher=disp,
    )
    assert res2["error"]["code"] == CALLBACK_ENDPOINT_ERROR
    assert res2["error"]["data"]["reason"] == "redirect_blocked"
    assert store.list_active() == []


@pytest.mark.asyncio
async def test_filter_authorization_scoping_and_secret_redaction(tmp_path: Path):
    clock = FakeClock()
    store = SubscriptionStore(tmp_path, clock=clock)
    url_a = "https://callbacks.example.com/a"
    url_b = "https://callbacks.example.com/b"
    sec_a = _make_secret(32, seed=21)
    sec_b = _make_secret(32, seed=22)
    receiver = MockCallbackServer({url_a: [sec_a], url_b: [sec_b]})
    disp = EventDispatcher(
        store_getter=lambda: store,
        transport=receiver.transport,
        enabled_check=lambda: True,
        principal_active=lambda _pid: True,
        clock=clock,
    )
    caller_a = _external_caller("tok_a", "chatgpt-a")
    caller_b = _external_caller("tok_b", "chatgpt-b")

    denied = await handle_event_rpc(
        1,
        "events/subscribe",
        {
            "name": EVENT_AGENT_MESSAGE,
            "arguments": {"thread_id": "t-private-other"},
            "delivery": {"mode": "webhook", "url": url_a, "secret": sec_a},
        },
        caller_a,
        dispatcher=disp,
        thread_participant_check=lambda tid, pid: False if tid == "t-private-other" else True,
    )
    assert denied["error"]["code"] == UNAUTHORIZED_FILTER

    denied_remote = await handle_event_rpc(
        2,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"session_id": "remote:peer-1:ses_9"},
            "delivery": {"mode": "webhook", "url": url_a, "secret": sec_a},
        },
        caller_a,
        dispatcher=disp,
    )
    assert denied_remote["error"]["code"] == UNAUTHORIZED_FILTER

    for idx, (caller, url, sec) in enumerate(((caller_a, url_a, sec_a), (caller_b, url_b, sec_b)), start=3):
        r1 = await handle_event_rpc(
            idx,
            "events/subscribe",
            {"name": EVENT_AGENT_MESSAGE, "arguments": {}, "delivery": {"mode": "webhook", "url": url, "secret": sec}},
            caller,
            dispatcher=disp,
        )
        assert "result" in r1
    r_app = await handle_event_rpc(
        10,
        "events/subscribe",
        {
            "name": EVENT_APPROVAL_REQUIRED,
            "arguments": {"approval_kind": "agent_action"},
            "delivery": {"mode": "webhook", "url": url_a, "secret": sec_a},
        },
        caller_a,
        dispatcher=disp,
    )
    assert "result" in r_app
    receiver.requests.clear()

    fake_pat = "ghp_" + "a1B2" * 9
    disp.emit_crosstalk_message(
        {
            "id": "m-reply-1",
            "thread": "t-123",
            "in_reply_to": "m-orig-1",
            "sender_id": "ses_worker",
            "sender_name": "Relay-Agent",
            "receiver_key": "mcp-token:tok_a",
            "text": f"Done! Token {fake_pat} must never leak.",
            "created_at": clock.now,
        }
    )
    await disp.join()

    assert len(receiver.requests) == 1
    assert receiver.requests[0]["url"] == url_a
    msg_data = receiver.requests[0]["payload"]["data"]
    assert msg_data["message_id"] == "m-reply-1"
    assert fake_pat not in msg_data["summary"]
    assert "[redacted]" in msg_data["summary"]

    receiver.requests.clear()
    disp.emit_notify_event(
        NotifyEvent(
            type_id="approval.agent_action",
            kind="agent_action",
            title="Approve session_send_message",
            ts=clock.now,
            session_id="ses_worker",
            session_ref="Relay-Agent",
            project="Carnivore.ai",
            instance_key="act_77",
        )
    )
    disp.emit_notify_event(
        NotifyEvent(
            type_id="session.permission",
            kind="PermissionRequest",
            title="Permission needed",
            ts=clock.now,
            session_id="ses_worker",
            session_ref="Relay-Agent",
            project="Carnivore.ai",
            instance_key="perm_88",
        )
    )
    await disp.join()

    assert len(receiver.requests) == 1
    app_data = receiver.requests[0]["payload"]["data"]
    assert app_data["approval_kind"] == "agent_action"
    assert app_data["owner_approval_required"] is True
    assert app_data["approval_id"] == "act_77"


@pytest.mark.asyncio
async def test_retries_fresh_signature_410_413_idempotency_replay_and_revocation(tmp_path: Path):
    clock = FakeClock()
    store = SubscriptionStore(tmp_path, clock=clock)
    url = "https://callbacks.example.com/retry"
    secret = _make_secret(32, seed=55)
    receiver = MockCallbackServer({url: [secret]})
    active_principals = {"mcp-token:tok_r"}

    async def fake_sleep(delay: float) -> None:
        clock.advance(delay)

    disp = EventDispatcher(
        store_getter=lambda: store,
        transport=receiver.transport,
        enabled_check=lambda: True,
        principal_active=lambda pid: pid in active_principals,
        retry_delays=(2.0, 5.0),
        clock=clock,
        sleep=fake_sleep,
    )
    caller = _external_caller("tok_r", "chatgpt-retry")

    evt1 = store.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "S1", "project": "P1", "status": "finished", "summary": "done 1"},
        event_id="evt_replay_1",
        occurred_at=clock.now,
    )
    assert evt1.seq == 1

    sub_res = await handle_event_rpc(
        1,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"session_id": "ses_1"},
            "delivery": {"mode": "webhook", "url": url, "secret": secret},
            "cursor": "0",
        },
        caller,
        dispatcher=disp,
    )
    sub_id = sub_res["result"]["id"]
    assert sub_res["result"]["truncated"] is False
    await disp.join()
    assert any(r["payload"].get("eventId") == "evt_replay_1" for r in receiver.requests)

    receiver.requests.clear()
    skip_outcome = await disp.deliver_one(sub_id, evt1)
    assert skip_outcome.status == "skipped" and skip_outcome.reason == "already_delivered"
    assert receiver.requests == []

    evt2 = store.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "S1", "project": "P1", "status": "finished", "summary": "done 2"},
        event_id="evt_retry_2",
        occurred_at=clock.now,
    )
    receiver.planned_statuses = [503, 200]
    outcome2 = await disp.deliver_one(sub_id, evt2)
    assert outcome2.status == "remote_accepted" and outcome2.attempts == 2
    assert len(receiver.requests) == 2
    ts1 = receiver.requests[0]["headers"]["webhook-timestamp"]
    ts2 = receiver.requests[1]["headers"]["webhook-timestamp"]
    assert receiver.requests[0]["headers"]["webhook-id"] == "evt_retry_2"
    assert receiver.requests[1]["headers"]["webhook-id"] == "evt_retry_2"
    assert int(ts2) > int(ts1)
    assert receiver.requests[0]["headers"]["webhook-signature"] != receiver.requests[1]["headers"]["webhook-signature"]
    assert verify_signature(
        webhook_id="evt_retry_2",
        timestamp=ts2,
        body=receiver.requests[1]["body"],
        signature_header=receiver.requests[1]["headers"]["webhook-signature"],
        secrets_list=[secret],
        now=clock.now,
    )

    receiver.requests.clear()
    evt3 = store.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "S1", "project": "P1", "status": "finished", "summary": "done 3"},
        event_id="evt_413",
        occurred_at=clock.now,
    )
    receiver.planned_statuses = [413]
    outcome3 = await disp.deliver_one(sub_id, evt3)
    assert outcome3.status == "failed" and outcome3.http_status == 413 and outcome3.attempts == 1
    assert len(receiver.requests) == 1

    receiver.requests.clear()
    active_principals.clear()
    evt4 = store.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "S1", "project": "P1", "status": "finished", "summary": "done 4"},
        event_id="evt_revoked",
        occurred_at=clock.now,
    )
    outcome4 = await disp.deliver_one(sub_id, evt4)
    assert outcome4.status == "revoked" and outcome4.attempts == 0
    assert receiver.requests == []
    assert store.get(sub_id) is None

    active_principals.add("mcp-token:tok_r")
    res_again = await handle_event_rpc(
        2,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"session_id": "ses_1"},
            "delivery": {"mode": "webhook", "url": url, "secret": secret},
        },
        caller,
        dispatcher=disp,
    )
    sub_id2 = res_again["result"]["id"]
    receiver.requests.clear()
    receiver.planned_statuses = [410]
    evt5 = store.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "S1", "project": "P1", "status": "finished", "summary": "done 5"},
        event_id="evt_410",
        occurred_at=clock.now,
    )
    outcome5 = await disp.deliver_one(sub_id2, evt5)
    assert outcome5.status == "gone" and outcome5.attempts == 1
    assert store.get(sub_id2) is None


def test_http_mcp_endpoint_auth_and_initialize_with_events_enabled(tmp_path: Path, monkeypatch):
    from src.api.auth import require_auth
    from src.api.mcp_admin_routes import router as admin_router
    from src.config import settings

    cfg_path = Path(settings.auth_config_file)
    cfg_path.write_text(json.dumps({"mcp": {"enabled": True, "events_enabled": True}}), encoding="utf-8")
    settings.drop_auth_config_cache()

    tstore = token_store.TokenStore(tmp_path)
    _row, raw_token = tstore.mint("chatgpt-bridge", "write")
    estore = SubscriptionStore(tmp_path)
    url = "https://callbacks.example.com/http-test"
    secret = _make_secret(32, seed=77)
    receiver = MockCallbackServer({url: [secret]})
    disp = EventDispatcher(
        store_getter=lambda: estore,
        transport=receiver.transport,
    )

    monkeypatch.setattr(token_store, "get_store", lambda: tstore)
    monkeypatch.setattr(mcp_events, "get_dispatcher", lambda: disp)
    monkeypatch.setattr("src.core.mcp.events.rpc.get_dispatcher", lambda: disp)
    monkeypatch.setattr("src.core.mcp.trusted_proxy.configured", lambda: [])

    app = FastAPI()
    app.state.session_manager = object()
    app.dependency_overrides[require_auth] = lambda: "owner"
    app.include_router(mcp_router)
    app.include_router(admin_router, prefix="/api/v1")

    r_non_local = TestClient(app).post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "events/list"})
    assert r_non_local.status_code == 403

    client = TestClient(app, client=("127.0.0.1", 50000))

    r_unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "events/list"})
    assert r_unauth.status_code == 401

    headers = {"Authorization": f"Bearer {raw_token}"}
    r_init = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
    )
    assert r_init.status_code == 200
    assert r_init.json()["result"]["capabilities"]["events"] == {}
    mcp_session_id = r_init.headers.get("Mcp-Session-Id")
    assert mcp_session_id

    r_sid_only = client.post(
        "/mcp",
        headers={"Mcp-Session-Id": mcp_session_id},
        json={"jsonrpc": "2.0", "id": 99, "method": "events/list"},
    )
    assert r_sid_only.status_code == 401

    r_list = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "events/list"})
    assert r_list.status_code == 200
    assert len(r_list.json()["result"]["events"]) == 3

    r_sub = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "events/subscribe",
            "params": {
                "name": EVENT_AGENT_MESSAGE,
                "arguments": {},
                "delivery": {"mode": "webhook", "url": url, "secret": secret},
            },
        },
    )
    assert r_sub.status_code == 200
    sub_id = r_sub.json()["result"]["id"]
    assert sub_id == derive_subscription_id(f"mcp-token:{_row['id']}", url, EVENT_AGENT_MESSAGE, {})
    assert estore.get(sub_id) is not None

    r_status = client.get("/api/v1/mcp-admin")
    assert r_status.status_code == 200
    assert r_status.json()["events_enabled"] is True

    r_off = client.put("/api/v1/mcp-admin/events", json={"enabled": False})
    assert r_off.status_code == 200 and r_off.json() == {"enabled": False}
    assert client.get("/api/v1/mcp-admin").json()["events_enabled"] is False
    r_dark = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 31, "method": "events/list"})
    assert r_dark.status_code == 200 and r_dark.json()["error"]["code"] == -32601

    r_on = client.put("/api/v1/mcp-admin/events", json={"enabled": True})
    assert r_on.status_code == 200 and r_on.json() == {"enabled": True}
    r_bad_cur = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 32, "method": "events/list", "params": {"cursor": "bogus"}},
    )
    assert r_bad_cur.status_code == 200 and r_bad_cur.json()["error"]["code"] == -32602

    r_rev = client.delete(f"/api/v1/mcp-admin/tokens/{_row['id']}")
    assert r_rev.status_code == 200
    assert estore.get(sub_id) is None

    r_after = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 4, "method": "events/list"})
    assert r_after.status_code == 401


@pytest.mark.asyncio
async def test_unrelated_project_rejection_loop_suppression_and_restart_recovery(tmp_path: Path):
    clock = FakeClock()
    store1 = SubscriptionStore(tmp_path, clock=clock)
    url = "https://callbacks.example.com/scoped"
    secret = _make_secret(32, seed=88)
    receiver = MockCallbackServer({url: [secret]})
    disp1 = EventDispatcher(
        store_getter=lambda: store1,
        transport=receiver.transport,
        enabled_check=lambda: True,
        principal_active=lambda _pid: True,
        clock=clock,
        loop_max_events=2,
        loop_window_s=60.0,
    )
    caller = _external_caller("tok_scope", "chatgpt-work")

    sub_res = await handle_event_rpc(
        1,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"project": "Carnivore.ai"},
            "delivery": {"mode": "webhook", "url": url, "secret": secret},
        },
        caller,
        dispatcher=disp1,
    )
    sub_id = sub_res["result"]["id"]
    receiver.requests.clear()

    disp1.emit_notify_event(
        NotifyEvent(
            type_id="session.finished",
            kind="Stop",
            title="turn finished",
            ts=clock.now,
            session_id="ses_other",
            session_ref="OtherAgent",
            project="OtherProject",
            instance_key="toast:other:1",
        )
    )
    await disp1.join()
    assert receiver.requests == []

    self_evt = store1.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={
            "session_id": "ses_bridge",
            "session_name": "Relay-Agent",
            "project": "Carnivore.ai",
            "status": "finished",
            "summary": "echoed",
        },
        event_id="evt_self_loop",
        correlation_id="corr_self",
        source_principal="mcp-token:tok_scope",
    )
    self_outcome = await disp1.deliver_one(sub_id, self_evt)
    assert self_outcome.status == "suppressed" and self_outcome.reason == "self_origin_loop"
    assert receiver.requests == []

    e1 = store1.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "Relay-Agent", "project": "Carnivore.ai", "status": "finished", "summary": "ok 1"},
        event_id="evt_ok_1",
        correlation_id="job_1",
    )
    e2 = store1.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "Relay-Agent", "project": "Carnivore.ai", "status": "finished", "summary": "ok 2"},
        event_id="evt_ok_2",
        correlation_id="job_2",
    )
    e3 = store1.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "Relay-Agent", "project": "Carnivore.ai", "status": "finished", "summary": "burst 3"},
        event_id="evt_burst_3",
        correlation_id="job_3",
    )
    assert (await disp1.deliver_one(sub_id, e1)).status == "remote_accepted"
    assert (await disp1.deliver_one(sub_id, e2)).status == "remote_accepted"
    burst_out = await disp1.deliver_one(sub_id, e3)
    assert burst_out.status == "suppressed" and burst_out.reason == "loop_rate_limit"
    assert len(receiver.requests) == 2

    clock.advance(65.0)
    await disp1.stop()
    store2 = SubscriptionStore(tmp_path, clock=clock)
    e4 = store2.record_event(
        event_name=EVENT_AGENT_FINISHED,
        data={"session_id": "ses_1", "session_name": "Relay-Agent", "project": "Carnivore.ai", "status": "finished", "summary": "after restart"},
        event_id="evt_after_restart",
        correlation_id="job_4",
    )
    disp2 = EventDispatcher(
        store_getter=lambda: store2,
        transport=receiver.transport,
        enabled_check=lambda: True,
        principal_active=lambda _pid: True,
        clock=clock,
    )
    receiver.requests.clear()
    refresh_res = await handle_event_rpc(
        2,
        "events/subscribe",
        {
            "name": EVENT_AGENT_FINISHED,
            "arguments": {"project": "Carnivore.ai"},
            "delivery": {"mode": "webhook", "url": url, "secret": secret},
            "cursor": str(e1.seq),
        },
        caller,
        dispatcher=disp2,
    )
    assert refresh_res["result"]["id"] == sub_id
    await disp2.join()

    delivered_ids = [r["payload"]["eventId"] for r in receiver.requests if "eventId" in r["payload"]]
    assert "evt_ok_1" not in delivered_ids
    assert "evt_ok_2" not in delivered_ids
    assert "evt_after_restart" in delivered_ids
    assert store2.get_delivery(sub_id, e4.event_id)["status"] == "remote_accepted"


@pytest.mark.asyncio
async def test_shared_agent_message_blocks_unscoped_notify_toasts_and_preserves_thread_isolation(tmp_path: Path):
    clock = FakeClock()
    store = SubscriptionStore(tmp_path, clock=clock)
    url_shared = "https://callbacks.example.com/shared"
    url_scoped = "https://callbacks.example.com/scoped"
    url_other = "https://callbacks.example.com/other"
    sec_shared = _make_secret(32, seed=91)
    sec_scoped = _make_secret(32, seed=92)
    sec_other = _make_secret(32, seed=93)
    receiver = MockCallbackServer({url_shared: [sec_shared], url_scoped: [sec_scoped], url_other: [sec_other]})

    disp = EventDispatcher(
        store_getter=lambda: store,
        transport=receiver.transport,
        enabled_check=lambda: True,
        principal_active=lambda _pid: True,
        clock=clock,
    )
    caller_a = _external_caller("tok_shared_a", "chatgpt-tunnel")
    caller_b = _external_caller("tok_shared_b", "other-client")

    r_shared = await handle_event_rpc(
        1,
        "events/subscribe",
        {"name": EVENT_AGENT_MESSAGE, "arguments": {}, "delivery": {"mode": "webhook", "url": url_shared, "secret": sec_shared}},
        caller_a,
        dispatcher=disp,
    )
    assert "result" in r_shared
    r_scoped = await handle_event_rpc(
        2,
        "events/subscribe",
        {
            "name": EVENT_AGENT_MESSAGE,
            "arguments": {"session_id": "ses_allowed"},
            "delivery": {"mode": "webhook", "url": url_scoped, "secret": sec_scoped},
        },
        caller_a,
        dispatcher=disp,
    )
    assert r_scoped["error"]["data"]["reason"] == "already_subscribed"
    assert r_scoped["error"]["data"]["subscriptionId"] == r_shared["result"]["id"]
    r_other = await handle_event_rpc(
        3,
        "events/subscribe",
        {"name": EVENT_AGENT_MESSAGE, "arguments": {}, "delivery": {"mode": "webhook", "url": url_other, "secret": sec_other}},
        caller_b,
        dispatcher=disp,
    )
    assert "result" in r_other
    receiver.requests.clear()

    disp.emit_notify_event(
        NotifyEvent(
            type_id="agent.message",
            kind="toast",
            title="Local status",
            details="Local toast from unrelated agent",
            ts=clock.now,
            session_id="ses_unrelated",
            session_ref="Acme-DLP",
            project="AcmeProject",
            instance_key="toast_unrelated_1",
        )
    )
    disp.emit_notify_event(
        NotifyEvent(
            type_id="agent.message",
            kind="toast",
            title="Scoped status",
            details="Explicitly scoped session toast",
            ts=clock.now,
            session_id="ses_allowed",
            session_ref="Scoped-Agent",
            project="Carnivore.ai",
            instance_key="toast_allowed_1",
        )
    )
    disp.emit_crosstalk_message(
        {
            "id": "m-shared-1",
            "thread": "t-work-abc",
            "in_reply_to": "m-req-1",
            "sender_id": "ses_agent_1",
            "sender_name": "Agent-One",
            "receiver_key": "mcp-token:tok_shared_a",
            "text": "Reply for chat A",
            "created_at": clock.now,
        }
    )
    await disp.join()

    shared_reqs = [r for r in receiver.requests if r["url"] == url_shared]
    scoped_reqs = [r for r in receiver.requests if r["url"] == url_scoped]
    other_reqs = [r for r in receiver.requests if r["url"] == url_other]

    assert [r["payload"]["data"]["message_id"] for r in shared_reqs] == ["m-shared-1"]
    assert shared_reqs[0]["payload"]["data"]["thread_id"] == "t-work-abc"
    assert shared_reqs[0]["payload"]["data"]["source"] == "crosstalk"
    assert scoped_reqs == []
    assert other_reqs == []

    sub_shared = store.get(r_shared["result"]["id"])
    assert sub_shared is not None
    replayed, _trunc, _head = store.replay_since(sub_shared, "0")
    assert [e.event_id for e in replayed] == ["evt_ct_m-shared-1"]


async def _noop_async() -> None:
    return None
