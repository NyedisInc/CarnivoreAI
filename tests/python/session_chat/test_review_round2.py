
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, List

import pytest

from src.core.session_chat import receipts, states
from src.core.session_chat.ports import STOP_UNKNOWN, ChatRefused
from src.core.session_chat.service import ChatService
from src.core.sessions import session_events
from src.core.session_delivery import port
from src.core.timeline import gate
from tests.python.session_chat.chat_helpers import (
    CONV_A, CONV_B, SESSION, STALE_T, FakeHost, MemoryStore, Transcript, feed_for, submitted_row,
)
from tests.python.session_chat.test_service import Rig, _refusal, _send_and_drain, _stopped

import src.core.session_delivery.one_shot  # noqa: F401


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    built = Rig(tmp_path)
    yield built
    if built.service._unsubscribe is not None:
        built.service._unsubscribe()


def _drain(rig: Rig) -> None:
    rig.run(lambda: rig.service.drain(SESSION))




def test_f1_send_again_after_a_stop_before_enter_needs_a_box_known_to_be_empty(rig: Rig) -> None:
    row = _stopped(rig)
    assert rig.host.box is None
    with pytest.raises(ChatRefused):
        rig.run(lambda: rig.service.send_again(row["id"]))
    assert len(rig.store.rows) == 1 and rig.row(row["id"])["state"] == states.UNCERTAIN


def test_f1_an_unknown_stop_may_be_sent_again_without_a_box_reader(rig: Rig) -> None:
    rig.host.adapter.plan = [RuntimeError("tmux failed")]
    row = _send_and_drain(rig, "who knows")
    fresh = rig.run(lambda: rig.service.send_again(row["id"]))
    assert fresh["state"] == states.QUEUED


def test_f1_the_owner_pressing_enter_later_never_makes_a_second_paste(rig: Rig) -> None:
    row = _stopped(rig)
    rig.host.box = False
    rig.host.adapter.plan = [_refusal("input_box_busy")]
    fresh = rig.run(lambda: rig.service.send_again(row["id"]))
    rig.transcript.human("stopped text")
    rig.host.adapter.plan = [None]
    _drain(rig)
    assert rig.host.adapter.sent == ["stopped text"]
    assert rig.row(fresh["id"])["state"] == states.SUPERSEDED




def test_f2_a_turn_end_before_the_post_submit_mark_does_not_open_send_again(rig: Rig) -> None:
    rig.host.adapter.on_deliver = rig.transcript.turn_duration
    row = _send_and_drain(rig, "hello")
    assert row["state"] == states.SUBMITTED
    rig.settle()
    assert rig.row(row["id"])["state"] == states.SUBMITTED
    rig.transcript.human("hello")
    rig.settle()
    assert rig.row(row["id"])["state"] == states.DELIVERED


def test_f2_a_turn_end_after_the_post_submit_mark_still_judges_the_row(rig: Rig) -> None:
    row = _send_and_drain(rig, "hello")
    rig.transcript.turn_duration()
    rig.settle()
    assert rig.row(row["id"])["state"] == states.UNCERTAIN




def test_f3_no_second_paste_while_the_first_row_is_unbound(rig: Rig) -> None:
    first = _send_and_drain(rig, "one")
    second = _send_and_drain(rig, "two")
    assert rig.host.adapter.sent == ["one"] and rig.row(second["id"])["state"] == states.QUEUED
    rig.transcript.human("one")
    _drain(rig)
    assert rig.host.adapter.sent == ["one", "two"] and rig.row(first["id"])["state"] == states.DELIVERED


def _held(rig: Rig) -> Any:
    row = _send_and_drain(rig, "later")
    rig.transcript.working_reply("busy")
    rig.transcript.queue("enqueue", "later")
    rig.settle()
    return rig.row(row["id"])


def test_f3_leave_it_is_an_exit_for_a_held_row_and_frees_the_next_one(rig: Rig) -> None:
    held = _held(rig)
    assert held["state"] == states.HELD_BY_CLAUDE
    queued = rig.run(lambda: rig.service.send(SESSION, "next"))
    _drain(rig)
    assert rig.host.adapter.sent == ["later"]
    left = rig.run(lambda: rig.service.leave_it(held["id"]))
    assert (left["state"], left["reason"], left["offer"]) == (states.UNCERTAIN, "left_alone", None)
    _drain(rig)
    assert rig.host.adapter.sent == ["later", "next"] and rig.row(queued["id"])["state"] == states.SUBMITTED


@pytest.mark.parametrize("kind,reason", [(session_events.ENDED, "session_ended"), (session_events.STARTED, "session_restarted")])
def test_f3_a_pane_death_or_new_pane_makes_unbound_rows_uncertain_unknown(rig: Rig, kind: str, reason: str) -> None:
    held = _held(rig)
    submitted = submitted_row(rig.store, rig.service.feed, "sent")
    done = rig.store.insert({"id": "cr_done", "session_uuid": SESSION, "body": "x", "state": states.ANSWERED})

    async def go() -> None:
        await rig.service.start()
        await session_events.emit(session_events.SessionEvent(kind=kind, tmux_name="t", session_uuid=SESSION, reason="created"))
    rig.run(go)
    for row_id in (held["id"], submitted["id"]):
        row = rig.row(row_id)
        assert (row["state"], row["reason"], row["stop_kind"], row["offer"]) == (states.UNCERTAIN, reason, STOP_UNKNOWN, None)
    assert rig.row(done["id"])["state"] == states.ANSWERED




def test_f4_a_submitted_row_follows_the_session_into_a_new_conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    a, b, current = Transcript(tmp_path, CONV_A), Transcript(tmp_path, CONV_B), [CONV_A]
    a.human("old")
    a.reply("old answer")
    store, feed = MemoryStore(), feed_for(a, b, conv_of_session=current)
    deps = receipts.Deps(store=store, feed=feed, notify=lambda _uuid: None)
    row = submitted_row(store, feed, "yes")
    current[0] = CONV_B
    b.human("yes")
    asyncio.run(receipts.reconcile(deps, SESSION))
    assert store.get(row["id"])["state"] == states.DELIVERED and store.get(row["id"])["conv"] == CONV_B


def test_f4_a_held_row_left_in_the_old_conversation_turns_uncertain_unknown(tmp_path: Path) -> None:
    a, b, current = Transcript(tmp_path, CONV_A), Transcript(tmp_path, CONV_B), [CONV_A]
    a.human("old")
    a.reply("old answer")
    store, feed = MemoryStore(), feed_for(a, b, conv_of_session=current)
    deps = receipts.Deps(store=store, feed=feed, notify=lambda _uuid: None)
    row = submitted_row(store, feed, "later")
    a.working_reply("busy")
    a.queue("enqueue", "later")
    asyncio.run(receipts.reconcile(deps, SESSION))
    assert store.get(row["id"])["state"] == states.HELD_BY_CLAUDE
    current[0] = CONV_B
    b.human("something else")
    asyncio.run(receipts.reconcile(deps, SESSION))
    got = store.get(row["id"])
    assert (got["state"], got["stop_kind"]) == (states.UNCERTAIN, STOP_UNKNOWN)




def _use_attempts(rig: Rig, row_id: str, used: int) -> None:
    rig.store.update(row_id, attempts=used)


def test_f5_twenty_attempts_then_the_row_waits_on_the_terminal(rig: Rig) -> None:
    row = rig.run(lambda: rig.service.send(SESSION, "hello"))
    _use_attempts(rig, row["id"], 20)
    _drain(rig)
    got = rig.row(row["id"])
    assert rig.host.adapter.sent == [] and (got["state"], got["reason"]) == (states.QUEUED, "waiting_on_terminal_input")


def test_f5_leave_it_ends_a_capped_wait_and_send_again_starts_over(rig: Rig) -> None:
    row = rig.run(lambda: rig.service.send(SESSION, "hello"))
    _use_attempts(rig, row["id"], 20)
    _drain(rig)
    left = rig.run(lambda: rig.service.leave_it(row["id"]))
    assert left["state"] == states.FAILED
    fresh = rig.run(lambda: rig.service.send_again(row["id"]))
    assert fresh["attempts"] == 0 and fresh["state"] == states.QUEUED




def test_f6_an_unexpected_error_in_the_paste_leaves_the_row_uncertain_not_sending(rig: Rig) -> None:
    rig.host.adapter.plan = [KeyError("boom")]
    row = rig.run(lambda: rig.service.send(SESSION, "hello"))
    with pytest.raises(KeyError):
        _drain(rig)
    got = rig.row(row["id"])
    assert (got["state"], got["stop_kind"]) == (states.UNCERTAIN, STOP_UNKNOWN)




def test_f7_a_hop_into_the_next_conversation_ignores_a_stale_equal_record(tmp_path: Path) -> None:
    a, b = Transcript(tmp_path, CONV_A), Transcript(tmp_path, CONV_B)
    a.human("old")
    a.reply("old answer")
    store, feed = MemoryStore(), feed_for(a, b)
    deps = receipts.Deps(store=store, feed=feed, notify=lambda _uuid: None)
    row = submitted_row(store, feed, "yes")
    a.continued_in(CONV_B)
    b.human("yes", stamp=STALE_T)
    fresh = b.human("yes")
    asyncio.run(receipts.reconcile(deps, SESSION))
    got = store.get(row["id"])
    assert got["state"] == states.DELIVERED and str(got["bound_event"]).split(":")[2] == str(fresh)


def test_f7_a_rewritten_file_ignores_a_stale_equal_record(tmp_path: Path) -> None:
    a = Transcript(tmp_path, CONV_A)
    a.human("old")
    a.reply("old answer")
    store, feed = MemoryStore(), feed_for(a)
    deps = receipts.Deps(store=store, feed=feed, notify=lambda _uuid: None)
    row = submitted_row(store, feed, "yes")
    a.path.write_bytes(b"")
    a.human("yes", stamp=STALE_T)
    for _ in range(3):
        asyncio.run(receipts.reconcile(deps, SESSION))
    assert store.get(row["id"])["state"] in (states.UNCERTAIN, states.SUBMITTED) and store.get(row["id"])["bound_event"] is None




def test_f8_a_record_that_binds_during_send_it_is_never_pushed_back_to_submitted(rig: Rig) -> None:
    row = _stopped(rig)

    async def submit_box(session_id: str, body: str) -> None:
        rig.transcript.human(body)
        await receipts.reconcile(rig.service._deps, SESSION)
    rig.host.submit_box = submit_box  # type: ignore[method-assign]
    answered = rig.run(lambda: rig.service.send_it(row["id"]))
    assert answered["state"] == states.DELIVERED and rig.row(row["id"])["state"] == states.DELIVERED




def test_f9_a_pass_does_nothing_while_the_feature_is_off(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    _send_and_drain(rig, "hello")
    reads: List[str] = []
    real = receipts.reconcile

    async def counting(deps: Any, session_uuid: str) -> bool:
        reads.append(session_uuid)
        return await real(deps, session_uuid)
    monkeypatch.setattr(receipts, "reconcile", counting)
    monkeypatch.setattr(gate, "switch_on", lambda: False)

    async def go() -> None:
        rig.service.kick(SESSION)
        await asyncio.gather(*[t for t in asyncio.all_tasks() if t is not asyncio.current_task()])
    rig.run(go)
    assert reads == []


def test_f9_there_is_no_dead_stop_method() -> None:
    assert not hasattr(ChatService, "stop")




def test_f10_budget_held_keeps_the_row_queued_with_the_code(rig: Rig) -> None:
    rig.host.adapter.plan = [_refusal("budget_held")]
    row = _send_and_drain(rig, "hello")
    assert (row["state"], row["reason"]) == (states.QUEUED, "budget_held")


def test_f10_receiver_instance_changed_is_resolved_once_then_held(rig: Rig) -> None:
    rig.host.adapter.plan = [_refusal("receiver_instance_changed"), None]
    row = _send_and_drain(rig, "hello")
    assert row["state"] == states.SUBMITTED and rig.host.adapter.sent == ["hello", "hello"]
    rig.host.adapter.plan = [_refusal("receiver_instance_changed")]
    held = _send_and_drain(rig, "again")
    rig.transcript.human("hello")
    _drain(rig)
    got = rig.row(held["id"])
    assert (got["state"], got["reason"]) == (states.QUEUED, "receiver_instance_changed")




@pytest.mark.parametrize("after", ["asleep", "gone", "dead"])
def test_f11_a_session_that_is_not_ready_after_the_wake_is_not_pasted_into(rig: Rig, after: str) -> None:
    rig.host.target_now = type(rig.host.target_now)("ses_1", asleep=True, dead=False)

    async def wake(session_uuid: str) -> None:
        rig.host.woken.append(session_uuid)
        rig.host.target_now = {"asleep": type(rig.host.target_now)("ses_1", asleep=True, dead=False), "gone": None,
                               "dead": type(rig.host.target_now)("ses_1", asleep=False, dead=True)}[after]
    rig.host.wake = wake  # type: ignore[method-assign]
    row = _send_and_drain(rig, "hello")
    assert rig.host.adapter.sent == [] and row["state"] == states.QUEUED and row["reason"]




def _many(rig: Rig, count: int) -> None:
    for n in range(count):
        rig.store.insert({"id": f"cr_m{n:04d}", "session_uuid": SESSION, "body": f"m{n}", "state": states.ANSWERED})


def test_f12_the_read_is_bounded_with_a_named_default_and_a_limit(rig: Rig) -> None:
    _many(rig, 205)
    listed = rig.run(lambda: rig.service.rows(SESSION))
    assert len(listed) == 200 and listed[-1]["id"] == "cr_m0204" and listed[0]["id"] == "cr_m0005"
    three = rig.run(lambda: rig.service.rows(SESSION, limit=3))
    assert [r["id"] for r in three] == ["cr_m0202", "cr_m0203", "cr_m0204"]


def test_f12_the_read_does_not_read_the_transcript_inline(rig: Rig) -> None:
    row = _send_and_drain(rig, "hello")
    rig.transcript.human("hello")

    async def go() -> Any:
        listed = await rig.service.rows(SESSION)
        await asyncio.gather(*[t for t in asyncio.all_tasks() if t is not asyncio.current_task()])
        return listed
    listed = rig.run(go)
    assert [r["state"] for r in listed] == [states.SUBMITTED]
    assert rig.row(row["id"])["state"] == states.DELIVERED


def test_f12_a_refusal_carries_no_http_status() -> None:
    assert not hasattr(ChatRefused("x", "y"), "status")
