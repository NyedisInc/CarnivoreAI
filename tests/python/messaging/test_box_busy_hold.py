
from __future__ import annotations

import asyncio
from contextlib import closing

import pytest

from src.core.messaging import events, store
from src.core.session_delivery.draft_retry import DraftRetry
from src.core.sessions import channel_delivery
from src.core.sessions.guarded_paste import PasteRefused

from .conftest import UUID_A, bind, received, rows

BOX_NOTICE = ("held for trader: it has unsent words in its input box. your message is waiting and goes in when the box is empty.")


@pytest.fixture
def busy_world(world, monkeypatch):
    state = {"draft": True, "attempts": 0}
    delivered = world.pasted

    async def deliver(app_state, session_id, text, meta=None, *, fresh_dialog_check=False):
        state["attempts"] += 1
        if state["draft"]:
            raise PasteRefused("input_box_busy", "the input box already holds text, so nothing was pasted")
        delivered.append({"session_id": session_id, "text": text})
        return channel_delivery.DeliveryResponse(pasted_bytes=len(text), submitted=True, delivered_via="paste", sent_text=text)

    monkeypatch.setattr(channel_delivery, "deliver_through_gates", deliver)
    world.rt.drainer._draft_retry = DraftRetry(lambda key: world.rt.drainer.wake(key), (0.05, 0.05, 0.05))
    world.busy = state
    return world


def _notices(world, prefix="held for"):
    return [s["text"] for s in world.provider.sent if s["text"].startswith(prefix)]


def test_a_text_held_for_a_draft_tells_the_sender_once_and_goes_in_soon_after_the_draft_is_cleared(busy_world):
    world = busy_world
    bind(world, UUID_A, default=True)

    async def go():
        await events.handle_event(world.rt, world.rt.providers[world.pid], received(1, "restart the feed"))
        await world.rt.drainer.drain(UUID_A)
        assert [r["reason"] for r in rows("held")] == ["input_box_busy"] and world.pasted == []
        world.busy["draft"] = False
        await asyncio.sleep(0.5)

    asyncio.run(go())
    assert _notices(busy_world) == [BOX_NOTICE]
    assert len(world.pasted) == 1 and "restart the feed" in world.pasted[0]["text"]
    assert rows("delivered") and not rows("held")


def test_a_draft_that_stays_gets_one_notice_bounded_looks_and_then_no_timer(busy_world):
    world = busy_world
    bind(world, UUID_A, default=True)

    async def go():
        await events.handle_event(world.rt, world.rt.providers[world.pid], received(1, "still there?"))
        await world.rt.drainer.drain(UUID_A)
        await asyncio.sleep(0.6)
        return list(world.rt.drainer._draft_retry._state.values())

    left = asyncio.run(go())
    assert world.busy["attempts"] == 1 + 3
    assert len(_notices(world)) == 1 and rows("held") and world.pasted == []
    assert all(handle is None for _, handle in left)


def test_nothing_held_arms_no_timer(busy_world):
    world = busy_world
    world.busy["draft"] = False
    bind(world, UUID_A, default=True)

    async def go():
        await events.handle_event(world.rt, world.rt.providers[world.pid], received(1, "hello"))
        await world.rt.drainer.drain(UUID_A)

    asyncio.run(go())
    assert len(world.pasted) == 1 and world.rt.drainer._draft_retry._state == {}


def test_a_held_text_survives_a_restart_and_is_attempted_on_boot(busy_world):
    world = busy_world
    bind(world, UUID_A, default=True)

    async def go():
        await events.handle_event(world.rt, world.rt.providers[world.pid], received(1, "after the restart"))
        await world.rt.drainer.drain(UUID_A)

    asyncio.run(go())
    assert rows("held")
    asyncio.run(world.rt.start())
    assert UUID_A in world.woken


def test_the_dialog_notice_is_unchanged_and_not_used_for_a_draft(busy_world):
    from src.core.messaging import notices

    assert "dialog" in notices.notice_text(notices.HELD, session="trader")
    assert "dialog" not in notices.notice_text(notices.BOX_BUSY, session="trader")
