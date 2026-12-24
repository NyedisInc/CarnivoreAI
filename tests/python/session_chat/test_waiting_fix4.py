
from __future__ import annotations

import asyncio
from typing import Any, List, Optional

import pytest

from src.config import wrapper_reader
from src.core import tmux_one_shot
from src.core.session_chat import sender as sender_mod, states, waiting
from src.core.session_chat.ports import Target
from src.core.session_delivery import input_lock, port
from src.core.session_one_shot_gate import OneShotRefused
from src.core.sessions import guarded_paste
from tests.helpers.one_shot_fakes import clear_screen  # noqa: F401
from tests.python.session_chat.chat_helpers import SESSION
from tests.python.session_chat.test_waiting import HOUR, World, world  # noqa: F401
from tests.python.session_delivery.test_gate_to_paste_wiring import SESSION_ID, WRAPPERS, GatedPane, _info, _state
from tests.python.tmux_one_shot.test_one_shot_owner_typing import _fast  # noqa: F401

ASKING = waiting.HOLD_AWAITING_OK
DEAD = Target("ses_1", asleep=False, dead=True)
LIVE = Target("ses_1", asleep=False, dead=False)


@pytest.fixture(autouse=True)
def _no_leftover_send_window(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(wrapper_reader, "configured_wrappers", lambda: WRAPPERS)
    input_lock._WINDOWS.clear()
    tmux_one_shot._PASTE_LOCKS.clear()
    yield
    input_lock._WINDOWS.clear()
    tmux_one_shot._PASTE_LOCKS.clear()


def _gate_options(check: Any) -> guarded_paste.GateOptions:
    return guarded_paste.GateOptions(require_empty_input=True, last_check=check)


def test_no_other_caller_passes_a_last_check() -> None:
    assert guarded_paste.GateOptions().last_check is None
    assert port.TextInput("x").last_check is None


@pytest.mark.parametrize("passes", [False, True])
def test_a_the_real_gate_runs_the_last_check_inside_the_pane_lock_after_the_wait(passes: bool, clear_screen: None) -> None:  # noqa: F811
    pane = GatedPane()
    seen: List[bool] = []

    async def check() -> None:
        seen.append(tmux_one_shot.pane_lock(pane.tmux_session).locked())
        if not passes:
            raise OneShotRefused(sender_mod.CODE_WAIT_OVER, "the wait is over")

    async def go() -> None:
        gated = await guarded_paste.check_through_gates(_state(pane, _info("claude", "claude", "wrapper")), SESSION_ID, "hello", _gate_options(check))
        async with tmux_one_shot.pane_lock(pane.tmux_session):
            sending = asyncio.ensure_future(guarded_paste.paste_gated(gated, SESSION_ID))
            await asyncio.sleep(0.2)
            assert seen == []
        await sending

    if passes:
        asyncio.run(go())
        assert pane.submitted == ["hello"] and seen == [True]
    else:
        with pytest.raises(guarded_paste.PasteRefused) as refused:
            asyncio.run(go())
        assert refused.value.code == sender_mod.CODE_WAIT_OVER
        assert seen == [True] and pane.submitted == [] and pane.box == "" and pane.enters == 0


def _check_in_lock(world: World, during: Any) -> None:
    real = world.host.adapter.deliver

    async def deliver(session_id: str, item: port.SessionInput) -> port.Receipt:
        during()
        return await real(session_id, item)

    world.host.adapter.deliver = deliver


def test_a_an_hour_that_passed_during_the_lock_wait_pastes_nothing_and_asks(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR - 5)
        _check_in_lock(world, lambda: world.age(10))
        await world.service.drain(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert world.sent == [] and (row["state"], row["reason"]) == (states.QUEUED, ASKING)
    assert world.alerts.raised == [(row["id"], SESSION, "pizza")]


def test_a_a_session_archived_and_gone_during_the_lock_wait_gets_nothing(world: World) -> None:  # noqa: F811
    def during() -> None:
        world.host.archived = True
        world.host.target_now = DEAD

    async def go() -> Any:
        row = await world.queue()
        _check_in_lock(world, during)
        await world.service.drain(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert world.sent == [] and (row["state"], row["reason"]) == (states.QUEUED, None) and world.alerts.raised == []


def test_a_an_unknown_archive_answer_does_not_block_a_young_message(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        _check_in_lock(world, lambda: setattr(world.host, "exists", None))
        await world.service.drain(SESSION)
        return world.row(row["id"])

    assert asyncio.run(go())["state"] == states.SUBMITTED and world.sent == ["hello"]


def test_a_the_check_does_no_slow_work(world: World) -> None:  # noqa: F811
    cards: List[str] = []
    real_target = world.host.target
    real_deliver = world.host.adapter.deliver
    inside: List[int] = []

    async def counting_target(uuid: str) -> Optional[Target]:
        cards.append(uuid)
        return await real_target(uuid)

    async def deliver(session_id: str, item: port.SessionInput) -> port.Receipt:
        before = len(cards)
        receipt = await real_deliver(session_id, item)
        inside.append(len(cards) - before)
        return receipt

    async def go() -> None:
        await world.queue()
        world.host.target = counting_target
        world.host.adapter.deliver = deliver
        await world.service.drain(SESSION)

    asyncio.run(go())
    assert world.sent == ["hello"] and inside == [0]


def test_b_a_running_session_takes_its_messages_although_its_record_is_archived(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.host.archived = True
        await world.service.drain(SESSION)
        return world.row(row["id"])

    assert asyncio.run(go())["state"] == states.SUBMITTED and world.sent == ["hello"]


@pytest.mark.parametrize("target", [Target("ses_1", asleep=True, dead=False), DEAD, None])
def test_b_archived_blocks_when_the_pane_is_not_live(world: World, target: Optional[Target]) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.host.archived = True
        world.host.target_now = target
        await world.service.drain(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert row["state"] == states.QUEUED and world.sent == [] and world.host.woken == []


def test_c_a_drop_during_the_wake_does_not_undo_a_send_now(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        first = await world.queue("first")
        second = await world.queue("second")
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        world.age(HOUR + 5)
        await world.service.drain(SESSION)
        await world.service.send_now(first["id"])
        real_wake = world.host.wake
        dropped: List[Any] = []

        async def wake(uuid: str) -> None:
            dropped.append(await world.service.drop(second["id"]))
            await real_wake(uuid)

        world.host.wake = wake
        await world.service.drain(SESSION)
        return world.row(first["id"]), world.row(second["id"])

    first, second = asyncio.run(go())
    assert first["state"] == states.SUBMITTED and world.sent == ["first"] and second["reason"] == waiting.REASON_DROPPED


def test_d_a_failed_list_read_after_a_drop_is_not_an_error(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()

        async def broken(uuid: str) -> Any:
            raise RuntimeError("the session list could not be read")

        world.host.target = broken
        return await world.service.drop(row["id"])

    dropped = asyncio.run(go())
    assert dropped["id"] and world.row(dropped["id"])["reason"] == waiting.REASON_DROPPED and world.host.woken == []


def test_d_no_alert_is_raised_for_a_session_archived_during_the_name_lookup(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 5)

        async def label(uuid: str) -> str:
            world.host.archived = True
            world.host.target_now = DEAD
            return "pizza"

        world.host.label = label
        await world.service.drain(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert row["reason"] == ASKING and world.alerts.raised == []


def _wake_that(world: World, change: Any, after: Optional[Target]) -> None:
    world.host.adapter.runs_last_check = False
    looks = {"after_wake": False}
    real_target = world.host.target

    async def wake(uuid: str) -> None:
        change()
        world.host.target_now = LIVE
        looks["after_wake"] = True

    async def target(uuid: str) -> Optional[Target]:
        answer = await real_target(uuid)
        if looks["after_wake"] and answer is LIVE:
            looks["after_wake"] = False
            world.host.target_now = after
        return answer

    world.host.wake = wake
    world.host.target = target


def test_e_claim_archived_during_the_wake_pastes_nothing(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        _wake_that(world, lambda: setattr(world.host, "archived", True), DEAD)
        await world.service.drain(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert world.sent == [] and row["state"] == states.QUEUED


def test_e_claim_an_hour_passing_during_the_wake_pastes_nothing(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        row = await world.queue()
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        _wake_that(world, lambda: world.age(HOUR + 5), LIVE)
        await world.service.drain(SESSION)
        return world.row(row["id"])

    row = asyncio.run(go())
    assert world.sent == [] and (row["state"], row["reason"]) == (states.QUEUED, ASKING)
