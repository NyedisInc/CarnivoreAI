
from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, Optional

import pytest

from src.core.session_chat import sender as sender_mod, states, waiting
from src.core.session_chat.ports import Target
from tests.python.session_chat.chat_helpers import SESSION
from tests.python.session_chat.test_waiting import HOUR, World, world  # noqa: F401

ASKING = waiting.HOLD_AWAITING_OK
ASLEEP = Target("ses_1", asleep=True, dead=False)


async def _two_asking_asleep(world: World) -> Any:
    first = await world.queue("A")
    second = await world.queue("B")
    world.host.target_now = ASLEEP
    world.age(HOUR + 5)
    await world.service.drain(SESSION)
    assert world.host.woken == [] and world.row(second["id"])["reason"] == ASKING
    return first, second


def test_1_dropping_the_message_ahead_sends_the_one_the_owner_released(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        first, second = await _two_asking_asleep(world)
        await world.service.send_now(second["id"])
        before = len(world.woken)
        await world.service.drop(first["id"])
        await asyncio.sleep(0.3)
        assert len(world.woken) > before, "the drain was not started for the released message"
        await world.service.drain(SESSION)
        return world.row(second["id"])

    row = asyncio.run(go())
    assert world.sent == ["B"] and row["state"] in (states.SUBMITTED, states.DELIVERED, states.ANSWERED)


def test_1_a_drop_never_wakes_a_session_whose_remaining_messages_all_ask(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        first, second = await _two_asking_asleep(world)
        before = len(world.woken)
        await world.service.drop(first["id"])
        await asyncio.sleep(0.3)
        assert len(world.woken) == before, "a drop started a drain although every remaining message still asks"
        return world.row(second["id"])

    row = asyncio.run(go())
    assert world.sent == [] and world.host.woken == [] and (row["state"], row["reason"]) == (states.QUEUED, ASKING)


def test_1_the_same_when_the_session_list_cannot_be_read_after_the_drop(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        first, second = await _two_asking_asleep(world)
        await world.service.send_now(second["id"])
        real_target = world.host.target
        calls = []

        async def flaky(uuid: str) -> Optional[Target]:
            calls.append(uuid)
            if len(calls) == 1:
                raise RuntimeError("the session list could not be read")
            return await real_target(uuid)

        world.host.target = flaky
        before = len(world.woken)
        await world.service.drop(first["id"])
        await asyncio.sleep(0.3)
        assert len(world.woken) > before, "the drain was not started for the released message"
        await world.service.drain(SESSION)
        return world.row(second["id"])

    row = asyncio.run(go())
    assert world.sent == ["B"] and row["state"] != states.QUEUED


def _broken_read(world: World, error: Any) -> None:
    real = world.host.row_state

    async def row_state(uuid: str) -> Optional[str]:
        if any(r["state"] == states.SENDING for r in world.store.rows.values()):
            if error is None:
                await asyncio.Event().wait()
            raise error
        return await real(uuid)

    world.host.row_state = row_state


@pytest.mark.parametrize("error", [sqlite3.OperationalError("database is locked"), None])
def test_2_and_3_a_failed_or_hanging_last_check_holds_the_row(world: World, monkeypatch: pytest.MonkeyPatch, error: Any) -> None:  # noqa: F811
    monkeypatch.setattr(sender_mod, "LAST_CHECK_SECONDS", 0.05)
    _broken_read(world, error)

    async def go() -> Any:
        row = await world.queue()
        await asyncio.wait_for(world.service.drain(SESSION), 5)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert world.sent == [] and row["state"] == states.QUEUED and row["reason"] == sender_mod.CODE_CHECK_UNREAD


def test_4_a_running_session_with_an_archived_record_raises_the_alert(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.host.archived = True
        world.age(HOUR + 5)
        await world.service.drain(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert (row["state"], row["reason"]) == (states.QUEUED, ASKING) and [r[0] for r in world.alerts.raised] == [row["id"]]


def test_4_an_archived_session_that_is_not_running_raises_none(world: World) -> None:  # noqa: F811
    async def go() -> None:
        await world.queue()
        world.host.archived = True
        world.host.target_now = Target("ses_1", asleep=False, dead=True)
        world.age(HOUR + 5)
        await world.service.expiry.sweep()

    asyncio.run(go())
    assert world.alerts.raised == []
