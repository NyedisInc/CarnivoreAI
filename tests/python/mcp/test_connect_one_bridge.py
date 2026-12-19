
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from src.api.connect_skill_routes import INSTALL_PROMPT, load_bundle
from src.core.mcp import connect_tools
from src.core.mcp.events.catalog import EVENT_AGENT_MESSAGE, list_events_for_caller
from src.core.mcp.events.dispatcher import EventDispatcher
from src.core.mcp.events.rpc import handle_event_rpc
from src.core.mcp.events.store import SubscriptionStore
from tests.python.mcp.test_mcp_events import FakeClock, MockCallbackServer, _external_caller, _make_secret


def _params(url: str, secret: str, arguments: dict | None = None) -> dict:
    return {"name": EVENT_AGENT_MESSAGE, "arguments": arguments or {}, "delivery": {"mode": "webhook", "url": url, "secret": secret}}


def _reply(msg_id: str, sender: str, thread: str, now: float) -> dict:
    return {"id": msg_id, "thread": thread, "in_reply_to": f"ask-{thread}", "sender_id": sender, "sender_name": sender,
            "receiver_key": "mcp-token:tok_me", "text": f"{sender} on {thread}", "created_at": now}


def _disp(store: SubscriptionStore, receiver: MockCallbackServer, clock: FakeClock) -> EventDispatcher:
    return EventDispatcher(store_getter=lambda: store, transport=receiver.transport, enabled_check=lambda: True,
                           principal_active=lambda _pid: True, retry_delays=(0.01,), clock=clock, sleep=lambda _s: asyncio.sleep(0))


@pytest.mark.asyncio
async def test_one_bridge_setup_repair_upgrade_and_two_chats_two_agents(tmp_path: Path, monkeypatch):
    clock = FakeClock()
    me = _external_caller("tok_me", "chatgpt-tunnel")
    url_old, url_bridge, url_new = (f"https://connectors.example.com/webhook/{n}" for n in ("per-thread", "bridge", "repair"))
    sec_old, sec_bridge, sec_new = (_make_secret(32, seed=s) for s in (41, 42, 43))
    receiver = MockCallbackServer({url_old: [sec_old], url_bridge: [sec_bridge], url_new: [sec_new]})

    old = SubscriptionStore(tmp_path, clock=clock)
    for args in ({"thread_id": "t-work-old"}, {"session_id": "ses_lead"}):
        old.upsert_subscription(principal_id="mcp-token:tok_me", principal_name="chatgpt-tunnel", event_name=EVENT_AGENT_MESSAGE,
                                arguments=args, callback_url=url_old, secret=sec_old, ttl_ms=3_600_000, now=clock.now)
    assert len(old.list_active(principal_id="mcp-token:tok_me")) == 2

    store = SubscriptionStore(tmp_path, clock=clock)
    assert store.list_active(principal_id="mcp-token:tok_me") == []
    assert len(store.list_retired()) == 2
    disp = _disp(store, receiver, clock)
    monkeypatch.setattr("src.core.mcp.events.get_store", lambda: store)
    monkeypatch.setattr("src.core.mcp.events.is_events_enabled", lambda: True)
    assert connect_tools.bridge_status(me) == {"events_enabled": True, "bridge": {"live": False, "subscription_id": None, "refresh_before": None}}

    listed = {e["name"]: e for e in list_events_for_caller(me)}
    assert listed[EVENT_AGENT_MESSAGE]["inputSchema"]["properties"] == {}

    refused = await handle_event_rpc(1, "events/subscribe", _params(url_bridge, sec_bridge, {"thread_id": "t-work-a"}), me, dispatcher=disp)
    assert refused["error"]["data"]["reason"] == "bridge_takes_no_filters"
    assert receiver.requests == []

    results = await asyncio.gather(*(handle_event_rpc(i, "events/subscribe", _params(url_bridge, sec_bridge), me, dispatcher=disp) for i in range(3)))
    bridge_id = results[0]["result"]["id"]
    assert all(r["result"]["id"] == bridge_id for r in results)
    status = connect_tools.bridge_status(me)
    assert status["bridge"]["live"] is True and status["bridge"]["subscription_id"] == bridge_id
    assert "url" not in str(status) and "whsec" not in str(status)

    receiver.requests.clear()
    for i, (url, sec, args) in enumerate(((url_new, sec_new, {}), (url_new, sec_new, {"thread_id": "t-work-b"}),
                                          (url_bridge, sec_bridge, {"session_id": "ses_worker"})), start=10):
        r = await handle_event_rpc(i, "events/subscribe", _params(url, sec, args), me, dispatcher=disp)
        assert r["error"]["data"]["reason"] == "already_subscribed"
        assert r["error"]["data"]["subscriptionId"] == bridge_id
    assert receiver.requests == []
    assert [s.id for s in store.list_active(principal_id="mcp-token:tok_me")] == [bridge_id]

    disp.emit_crosstalk_message(_reply("m-1", "ses_lead", "t-work-a", clock.now))
    disp.emit_crosstalk_message(_reply("m-2", "ses_worker", "t-work-b", clock.now))
    disp.emit_crosstalk_message(_reply("m-3", "ses_worker", "t-work-a", clock.now))
    await disp.join()
    got = sorted((r["payload"]["data"]["message_id"], r["payload"]["data"]["thread_id"], r["payload"]["data"]["session_id"])
                 for r in receiver.requests if r["url"] == url_bridge)
    assert got == [("m-1", "t-work-a", "ses_lead"), ("m-2", "t-work-b", "ses_worker"), ("m-3", "t-work-a", "ses_worker")]
    assert [r for r in receiver.requests if r["url"] != url_bridge] == []


def test_skill_bundle_is_versioned_hashed_and_generic():
    bundle = load_bundle()
    assert bundle["name"] == "carnivore-connect" and re.fullmatch(r"\d+\.\d+\.\d+", bundle["version"])
    assert [f["path"] for f in bundle["files"]] == ["SKILL.md", "agents/openai.yaml", "assets/icon.svg"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in bundle["files"])
    assert bundle["install_prompt"] == INSTALL_PROMPT
    text = "\n".join(f["content"] for f in bundle["files"])
    assert "connect_bridge_status" in text and "already_subscribed" in text
    for leak in (r"sub_[0-9a-f]{6}", r"mcp-token:", r"tok_[A-Za-z0-9]", r"whsec_", r"ses_[0-9a-f]{4}", r"/Users/", r"t-work-[0-9a-f]{4}"):
        assert not re.search(leak, text), leak


def test_connect_skill_http_route_serves_bundle():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api import connect_skill_routes
    from src.api.auth import require_auth

    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: {"sub": "owner"}
    app.include_router(connect_skill_routes.router, prefix="/api/v1")
    resp = TestClient(app).get("/api/v1/connect-skill")
    assert resp.status_code == 200
    assert resp.json()["name"] == "carnivore-connect"
