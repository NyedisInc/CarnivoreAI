
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from src.core.session_chat import receipts, states
from src.core.session_chat.ports import STOP_UNKNOWN, ChatRefused, Target
from src.core.sessions import session_events
from src.core.timeline import gate
from tests.python.session_chat.chat_helpers import CONV_A, CONV_B, SESSION, MemoryStore, Transcript, feed_for, submitted_row
from tests.python.session_chat.test_review_round2 import _drain, _held
from tests.python.session_chat.test_service import Rig, _refusal, _send_and_drain


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    built = Rig(tmp_path)
    yield built
    if built.service._unsubscribe is not None:
        built.service._unsubscribe()


def test_f1_a_left_uncertain_row_never_steals_the_record_of_a_new_row_that_is_sending(rig: Rig) -> None:
    old = _held(rig)
    rig.run(lambda: rig.service.leave_it(old["id"]))
    rig.transcript.turn_duration()
    rig.settle()
    real = rig.host.adapter.deliver

    async def deliver(session_id, item):
        out = await real(session_id, item)
        rig.transcript.human(item.text)
        await receipts.reconcile(rig.service._deps, SESSION)
        return out
    rig.host.adapter.deliver = deliver
    new = _send_and_drain(rig, "later")
    rig.transcript.reply("done")
    rig.transcript.turn_duration()
    rig.settle()
    assert rig.row(new["id"])["state"] != states.UNCERTAIN, "the new row lost its own record to a left-alone row"
    assert rig.row(old["id"])["state"] == states.UNCERTAIN


def test_f2_a_boot_readopt_does_not_make_a_queued_in_claude_row_resendable(rig: Rig) -> None:
    held = _held(rig)

    async def go() -> None:
        await rig.service.start()
        await session_events.emit(session_events.SessionEvent(kind=session_events.STARTED, tmux_name="t", session_uuid=SESSION, reason="readopted"))
    rig.run(go)
    assert rig.row(held["id"])["state"] == states.HELD_BY_CLAUDE
    with pytest.raises(ChatRefused):
        rig.run(lambda: rig.service.send_again(held["id"]))
    _drain(rig)
    assert rig.host.adapter.sent == ["later"], "a pane that survived a server restart got a second copy"


def test_f3_a_submitted_row_with_no_turn_end_has_an_owner_exit_and_frees_the_next(rig: Rig) -> None:
    first = _send_and_drain(rig, "one")
    assert first["state"] == states.SUBMITTED
    second = _send_and_drain(rig, "two")
    assert rig.row(second["id"])["reason"] == "previous_message_in_flight"
    left = rig.run(lambda: rig.service.leave_it(first["id"]))
    assert (left["state"], left["reason"], left["stop_kind"]) == (states.UNCERTAIN, "left_alone", "unknown")
    _drain(rig)
    assert rig.host.adapter.sent == ["one", "two"]


def test_f1_a_left_alone_row_is_not_carried_into_a_new_conversation(tmp_path: Path) -> None:
    a, b, current = Transcript(tmp_path, CONV_A), Transcript(tmp_path, CONV_B), [CONV_A]
    a.human("old")
    a.reply("old answer")
    store, feed = MemoryStore(), feed_for(a, b, conv_of_session=current)
    deps = receipts.Deps(store=store, feed=feed, notify=lambda _uuid: None)
    row = submitted_row(store, feed, "yes", state=states.UNCERTAIN)
    store.update(row["id"], reason="left_alone", stop_kind=STOP_UNKNOWN)
    current[0] = CONV_B
    b.human("yes")
    asyncio.run(receipts.reconcile(deps, SESSION))
    asyncio.run(receipts.reconcile(deps, SESSION))
    got = store.get(row["id"])
    assert (got["state"], got["conv"]) == (states.UNCERTAIN, CONV_A)


def test_f4_a_busy_box_costs_no_attempt(rig: Rig) -> None:
    rig.host.adapter.plan = [_refusal("input_box_busy")]
    row = rig.run(lambda: rig.service.send(SESSION, "hello"))
    for _ in range(30):
        _drain(rig)
    got = rig.row(row["id"])
    assert got["attempts"] == 0 and (got["state"], got["reason"]) == (states.QUEUED, "input_box_busy")


def test_f4_a_row_held_on_the_pane_is_not_retried_by_a_batch_without_a_turn_end(rig: Rig) -> None:
    rig.host.adapter.plan = [_refusal("input_box_busy")]
    row = rig.run(lambda: rig.service.send(SESSION, "hello"))
    _drain(rig)
    woken: list = []
    rig.service.outbox.wake = woken.append  # type: ignore[method-assign]
    batch = lambda *kinds: type("B", (), {"session_uuid": SESSION, "file_key": "main", "events": tuple(type("E", (), {"kind": k})() for k in kinds)})()  # noqa: E731
    from src.core.timeline.model import Kind

    async def go() -> None:
        rig.service._on_batch(batch(Kind.REPLY))
        await asyncio.sleep(0.05)
        assert woken == [] and rig.row(row["id"])["reason"] == "input_box_busy"
        rig.service._on_batch(batch(Kind.TURN_END))
        await asyncio.sleep(0.05)
    rig.run(go)
    assert woken == [SESSION]


def test_f5_a_receiver_change_that_needed_a_wake_pastes_only_a_row_it_holds(rig: Rig) -> None:
    rig.host.adapter.plan = [_refusal("receiver_instance_changed"), None]
    seen: list = []

    def at_paste() -> None:
        seen.append(rig.store.pending(SESSION) and "queued" or rig.store.for_session(SESSION)[0]["state"])
        rig.host.target_now = Target("ses_1", asleep=True, dead=False)
    rig.host.adapter.on_deliver = at_paste
    rig.run(lambda: rig.service.send(SESSION, "hello"))
    _drain(rig)
    assert seen[1:] == [states.SENDING], f"the second paste ran on a row in state {seen[1:]}"


def test_f6_a_record_written_while_the_row_was_held_is_not_its_message(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.core.session_chat.waiting.WAIT_LIMIT_SECONDS", 1e9)
    from datetime import datetime, timezone
    from tests.python.session_chat.chat_helpers import STAMP_BASE

    def stamp(seconds: float) -> str:
        return datetime.fromtimestamp(STAMP_BASE + seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    rig.service.sender._clock = lambda: STAMP_BASE + 100.0
    rig.host.adapter.on_deliver = lambda: rig.transcript.human("hello", stamp=stamp(50))
    row = _send_and_drain(rig, "hello")
    rig.settle()
    assert rig.row(row["id"])["state"] == states.SUBMITTED


def test_f7_a_pass_with_the_switch_off_reads_nothing(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list = []
    real = rig.store.for_session
    rig.store.for_session = lambda *a, **k: reads.append(a) or real(*a, **k)  # type: ignore[method-assign]
    monkeypatch.setattr(gate, "switch_on", lambda: False)
    rig.service.active.add(SESSION)
    rig.service._reading.add(SESSION)
    rig.run(lambda: rig.service.refresh(SESSION))
    assert reads == [] and SESSION not in rig.service._reading and SESSION not in rig.service.active


def test_send_again_with_a_failed_insert_leaves_the_message_resendable(rig: Rig) -> None:
    row = _held(rig)
    rig.run(lambda: rig.service.leave_it(row["id"]))
    real = rig.store.insert

    def broken(_row: Any) -> Any:
        raise OSError("disk full")

    rig.store.insert = broken
    before = dict(rig.row(row["id"]))
    with pytest.raises(OSError):
        rig.run(lambda: rig.service.send_again(row["id"]))
    assert rig.row(row["id"])["state"] == before["state"] and rig.row(row["id"])["state"] != states.SUPERSEDED
    rig.store.insert = real
    fresh = rig.run(lambda: rig.service.send_again(row["id"]))
    assert fresh["replaces"] == row["id"] and rig.row(row["id"])["state"] == states.SUPERSEDED
