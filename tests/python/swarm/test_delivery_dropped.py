from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.core.swarm import body, delivery, delivery_dropped, push, store, thread_port


class Port:

    def __init__(self) -> None:
        self.cards: list = []

    async def post_card(self, key, kind, title, text, ref):
        self.cards.append((key, kind, title, text, ref))
        return 1


@pytest.fixture()
def posted(monkeypatch):
    agents = {1: {"id": 1, "thread_key": "agent:1", "parent_id": None, "display_name": "Alpha"},
              2: {"id": 2, "thread_key": "agent:2", "parent_id": 1, "display_name": "Loki"}}
    port = Port()

    async def run_db(fn):
        return fn(None)

    monkeypatch.setattr(thread_port, "get", lambda: port)
    monkeypatch.setattr(body, "run_db", run_db)
    monkeypatch.setattr(store, "get_agent", lambda _conn, agent_id: agents.get(agent_id))
    monkeypatch.setattr(push, "notify_thread", lambda key: None)
    return port.cards


def test_a_dropped_owner_message_is_told_in_the_agents_own_thread(posted):
    asyncio.run(delivery_dropped._post(2, "owner", "owner_chat", delivery_dropped.EXPIRED, 1800.0))
    assert len(posted) == 1
    key, kind, title, text, ref = posted[0]
    assert (key, kind, title) == ("agent:2", "info", "message not delivered") and ref.startswith("delivery_dropped:2:")
    assert text.startswith("your message to Loki was not delivered") and "30 minutes" in text and "send it again" in text


def test_a_dropped_agent_text_is_told_to_the_parent_thread(posted):
    asyncio.run(delivery_dropped._post(2, "data", "wake_prompt", delivery_dropped.REFUSED))
    assert posted[0][0] == "agent:1" and posted[0][3].startswith("a wake prompt for Loki was not delivered")


def test_a_text_that_expires_in_the_drain_is_announced(monkeypatch):
    told: list = []
    monkeypatch.setattr(delivery_dropped, "announce", lambda args, reason, code=None, window_s=None: told.append((args[1], args[3], args[4], reason)))
    monkeypatch.setattr(delivery, "RETRY_S", 0)

    async def busy(*_args):
        return "retry", "input_box_busy"

    monkeypatch.setattr(delivery, "_attempt", busy)

    async def run() -> str:
        outcome = await delivery.deliver_text(SimpleNamespace(), 7, "hello", source="owner_chat", authority="owner",
                                              owner_message_ref="huddle:msg:1", window_s=0.0)
        await asyncio.sleep(0.05)
        return outcome

    assert asyncio.run(run()) == "held"
    assert told == [(7, "owner_chat", "owner", delivery_dropped.EXPIRED)]
