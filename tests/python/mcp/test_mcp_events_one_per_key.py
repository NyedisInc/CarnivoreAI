
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from src.core.mcp.events.catalog import EVENT_AGENT_MESSAGE
from src.core.mcp.events.dispatcher import EventDispatcher
from src.core.mcp.events.rpc import handle_event_rpc
from src.core.mcp.events.store import SubscriptionStore, derive_subscription_id
from tests.python.mcp.test_mcp_events import FakeClock, MockCallbackServer, _external_caller, _make_secret


def _subscribe_params(url: str, secret: str) -> dict:
    return {"name": EVENT_AGENT_MESSAGE, "arguments": {}, "delivery": {"mode": "webhook", "url": url, "secret": secret}}


def _reply(msg_id: str, sender: str, receiver_key: str, now: float) -> dict:
    return {
        "id": msg_id,
        "thread": "t-bridge",
        "in_reply_to": "m-ask",
        "sender_id": sender,
        "sender_name": sender,
        "receiver_key": receiver_key,
        "text": f"reply from {sender}",
        "created_at": now,
    }


@pytest.mark.asyncio
async def test_second_url_refused_one_row_one_push_each_no_cross_principal(tmp_path: Path):
    clock = FakeClock()
    store = SubscriptionStore(tmp_path, clock=clock)
    url_1 = "https://connectors.example.com/webhook/automation-1"
    url_2 = "https://connectors.example.com/webhook/automation-2"
    url_other = "https://connectors.example.com/webhook/other-account"
    sec_1, sec_2, sec_o = _make_secret(32, seed=1), _make_secret(32, seed=2), _make_secret(32, seed=3)
    receiver = MockCallbackServer({url_1: [sec_1], url_2: [sec_2], url_other: [sec_o]})

    def make_disp(s: SubscriptionStore) -> EventDispatcher:
        return EventDispatcher(
            store_getter=lambda: s,
            transport=receiver.transport,
            enabled_check=lambda: True,
            principal_active=lambda _pid: True,
            retry_delays=(0.01,),
            clock=clock,
            sleep=lambda _s: asyncio.sleep(0),
        )

    disp = make_disp(store)
    me = _external_caller("tok_me", "chatgpt-tunnel")
    other = _external_caller("tok_other", "chatgpt-other")

    first, second = await asyncio.gather(
        handle_event_rpc(1, "events/subscribe", _subscribe_params(url_1, sec_1), me, dispatcher=disp),
        handle_event_rpc(2, "events/subscribe", _subscribe_params(url_2, sec_2), me, dispatcher=disp),
    )
    won = [r for r in (first, second) if "result" in r]
    lost = [r for r in (first, second) if "error" in r]
    assert len(won) == 1 and len(lost) == 1
    live_id = won[0]["result"]["id"]
    assert lost[0]["error"]["code"] == -32602
    assert lost[0]["error"]["data"]["reason"] == "already_subscribed"
    assert lost[0]["error"]["data"]["subscriptionId"] == live_id
    live_url = store.get(live_id).callback_url
    loser_url = url_2 if live_url == url_1 else url_1
    loser_sec = sec_2 if live_url == url_1 else sec_1

    receiver.requests.clear()
    third = await handle_event_rpc(3, "events/subscribe", _subscribe_params(loser_url, loser_sec), me, dispatcher=disp)
    assert third["error"]["data"]["subscriptionId"] == live_id
    assert receiver.requests == []

    before = store.get(live_id).expires_at
    clock.advance(60)
    live_sec = sec_1 if live_url == url_1 else sec_2
    again = await handle_event_rpc(4, "events/subscribe", _subscribe_params(live_url, live_sec), me, dispatcher=disp)
    assert again["result"]["id"] == live_id
    assert store.get(live_id).expires_at == before + 60

    theirs = await handle_event_rpc(5, "events/subscribe", _subscribe_params(url_other, sec_o), other, dispatcher=disp)
    assert "result" in theirs

    store = SubscriptionStore(tmp_path, clock=clock)
    disp = make_disp(store)
    assert [s.id for s in store.list_active(principal_id="mcp-token:tok_me")] == [live_id]
    assert len(store.list_active()) == 2
    after = await handle_event_rpc(6, "events/subscribe", _subscribe_params(loser_url, loser_sec), me, dispatcher=disp)
    assert after["error"]["data"]["subscriptionId"] == live_id

    receiver.requests.clear()
    disp.emit_crosstalk_message(_reply("m-a", "agent-a", "mcp-token:tok_me", clock.now))
    disp.emit_crosstalk_message(_reply("m-b", "agent-b", "mcp-token:tok_me", clock.now))
    await disp.join()
    pushes = [r for r in receiver.requests if r["payload"].get("name") == EVENT_AGENT_MESSAGE]
    assert [r["url"] for r in pushes] == [live_url, live_url]
    assert sorted(r["payload"]["data"]["sender_name"] for r in pushes) == ["agent-a", "agent-b"]


def test_migration_keeps_newest_live_row_and_retires_the_rest_deleting_none(tmp_path: Path):
    clock = FakeClock()
    SubscriptionStore(tmp_path, clock=clock)
    db = tmp_path / "mcp_events.db"
    pid = "mcp-token:tok_me"
    urls = ["https://connectors.example.com/a", "https://connectors.example.com/b", "https://connectors.example.com/c"]
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP INDEX idx_mcp_subs_one_per_key")
        for i, url in enumerate(urls):
            conn.execute(
                """INSERT INTO mcp_event_subscriptions (id, principal_id, principal_name, event_name, arguments_json,
                   callback_url, secret, created_at, updated_at, expires_at) VALUES (?, ?, 'x', ?, '{}', ?, 's', ?, ?, ?)""",
                (derive_subscription_id(pid, url, EVENT_AGENT_MESSAGE, {}), pid, EVENT_AGENT_MESSAGE, url,
                 clock.now + i, clock.now + i, clock.now + 3600),
            )
        conn.commit()

    store = SubscriptionStore(tmp_path, clock=clock)
    live = store.list_active()
    assert [s.callback_url for s in live] == [urls[2]]
    assert sorted(s.callback_url for s in store.list_retired()) == urls[:2]
    clock.advance(7200)
    store.prune_expired()
    assert len(store.list_retired()) == 2
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mcp_event_subscriptions").fetchone()[0] == 2
