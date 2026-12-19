
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, List

import pytest

from src.api import session_crud_routes
from src.core.session_chat import states, waiting
from src.core.session_chat.live import LiveHost
from src.core.session_delivery import port
from src.core.sessions import session_events
from tests.python.session_chat.chat_helpers import SESSION
from tests.python.session_chat.test_waiting import HOUR, World, world  # noqa: F401

ASKING = waiting.HOLD_AWAITING_OK


def _during_the_paste(world: World, act: Callable[[], Awaitable[Any]]) -> None:
    real, calls = world.host.adapter.deliver, []

    async def deliver(session_id: str, item: Any) -> Any:
        if not calls:
            calls.append(1)
            await act()
        return await real(session_id, item)

    world.host.adapter.deliver = deliver


async def _event(world: World, kind: str, reason: str) -> None:
    await world.service._on_session_event(session_events.SessionEvent(kind=kind, tmux_name="t", reason=reason, session_uuid=SESSION))


@pytest.mark.parametrize("other", ["send_now", "send", "drop"])
def test_1_a_send_now_survives_another_press_while_it_is_being_sent(world: World, other: str) -> None:  # noqa: F811
    async def go() -> Any:
        first, second = await world.queue("A"), await world.queue("B")
        world.age(HOUR + 5)
        await world.service.drain(SESSION)
        assert world.row(first["id"])["reason"] == ASKING

        async def act() -> None:
            assert world.row(first["id"])["state"] == states.SENDING
            await (world.service.send(SESSION, "C") if other == "send" else getattr(world.service, other)(second["id"]))
            await world.service.expiry.rearm()

        await world.service.send_now(first["id"])
        _during_the_paste(world, act)
        await world.service.drain(SESSION)
        sent = world.row(first["id"])
        await world.service.expiry.rearm()
        return sent, dict(world.service.waiting._since)

    sent, remembered = asyncio.run(go())
    assert world.sent[:1] == ["A"] and sent["state"] == states.SUBMITTED
    assert sent["id"] not in remembered, "a finished message leaves nothing behind"


def test_1_a_message_released_while_the_timer_reads_the_store_keeps_its_time(world: World) -> None:  # noqa: F811
    async def go() -> bool:
        made: List[str] = []

        def stale(real: Callable[..., Any]) -> Callable[..., Any]:
            def read(*args: Any) -> Any:
                before = real(*args)
                if not made:
                    made.append(world.store.insert({"id": "cr_late", "session_uuid": SESSION, "body": "late", "state": states.QUEUED})["id"])
                    world.service.waiting._since[made[0]] = world.clock()
                return before
            return read

        world.store.sessions_with, world.store.queued = stale(world.store.sessions_with), stale(world.store.queued)
        await world.service.waiting.next_expiry()
        return made[0] in world.service.waiting._since

    assert asyncio.run(go())


@pytest.mark.parametrize("passed", [False, True])
def test_2_a_message_held_after_its_paste_is_always_counted_down(world: World, passed: bool) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()

        async def act() -> None:
            await world.service.expiry.rearm()

        def slow_paste() -> None:
            if passed:
                world.age(HOUR + 5)

        _during_the_paste(world, act)
        world.host.adapter.on_deliver = slow_paste
        world.host.adapter.plan = [port.DeliveryRefused("tmux", "input_box_busy", "busy")]
        await world.service.drain(SESSION)
        assert world.row(row["id"])["state"] == states.QUEUED
        if not passed:
            await asyncio.sleep(0.02)
            assert world.service.expiry.pending(), "nothing will ask for this message"
            world.age(HOUR + 5)
            world.service.expiry._due()
        await asyncio.sleep(0.3)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert (row["state"], row["reason"]) == (states.QUEUED, ASKING) and [r[0] for r in world.alerts.raised] == [row["id"]]


def test_2_a_message_past_its_hour_in_the_middle_of_a_paste_sets_no_timer(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.store.set_status([row["id"]], states.SENDING)
        before = await world.service.waiting.next_expiry()
        world.age(HOUR + 5)
        return before, await world.service.waiting.next_expiry()

    before, after = asyncio.run(go())
    assert before is not None and after is None


@pytest.mark.parametrize("order", ["archived_then_ends", "ends_then_archived"])
def test_3_an_archived_session_that_stops_takes_its_alert_down(world: World, order: str) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 5)
        await world.service.expiry.sweep()
        assert world.alerts.open == {row["id"]}
        if order == "archived_then_ends":
            world.host.archived = True
            await world.service.on_listing_changed(SESSION)
            assert world.alerts.open == {row["id"]}
            await _event(world, session_events.ENDED, "destroyed")
        else:
            await _event(world, session_events.ENDED, "destroyed")
            assert world.alerts.open == {row["id"]}
            world.host.archived = True
            world.age(1)
            await world.service.on_listing_changed(SESSION)
        gone, kept = set(world.alerts.open), world.row(row["id"])
        world.host.archived = False
        await world.service.on_listing_changed(SESSION)
        return row["id"], gone, kept, set(world.alerts.open)

    row_id, gone, kept, back = asyncio.run(go())
    assert gone == set() and (kept["state"], kept["reason"]) == (states.QUEUED, ASKING) and back == {row_id}


@pytest.mark.parametrize("noticed_by", ["the_archive", "a_drain"])
def test_3_a_stop_that_raised_no_event_is_noticed_too(world: World, noticed_by: str) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 5)
        await world.service.expiry.sweep()
        assert world.alerts.open == {row["id"]}
        world.host.archived = True
        if noticed_by == "a_drain":
            await world.service.on_listing_changed(SESSION)
            assert world.alerts.open == {row["id"]}
        else:
            world.host.stale_card = world.host.target_now
        world.host.target_now = None
        await (world.service.drain if noticed_by == "a_drain" else world.service.on_listing_changed)(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert world.alerts.open == set() and (row["state"], row["reason"]) == (states.QUEUED, ASKING) and world.sent == []


def test_3_the_live_host_drops_the_listing_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    dropped: List[int] = []
    monkeypatch.setattr(session_crud_routes.OWNER_LISTING_CACHE, "invalidate", lambda: dropped.append(1))
    LiveHost(SimpleNamespace(state=SimpleNamespace(session_manager=None))).forget_listing()
    assert dropped == [1]


@pytest.mark.parametrize("how", ["started", "a_minute_later"])
def test_3_the_end_is_not_believed_for_ever(world: World, how: str) -> None:  # noqa: F811
    async def go() -> int:
        await world.queue()
        world.host.archived = True
        await _event(world, session_events.ENDED, "destroyed")
        world.age(HOUR + 5 if how == "a_minute_later" else 1)
        if how == "started":
            await _event(world, session_events.STARTED, "readopted")
            assert not await world.service.waiting._blocked(SESSION)
            world.age(HOUR + 5)
        await world.service.expiry.sweep()
        return len(world.alerts.open)

    assert asyncio.run(go()) == 1
