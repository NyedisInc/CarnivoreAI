
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, List, Tuple

import pytest

from src.core.session_chat import receipts, states
from src.core.session_chat.ports import OFFER_SEND_IT, STOP_BEFORE_ENTER, STOP_NOT_SUBMITTED, STOP_UNKNOWN, ChatRefused
from src.core.session_chat.service import ChatService
from src.core.session_delivery import port
from src.core.timeline import gate
from src.plugins.sessionchat import routes
from tests.python.session_chat.chat_helpers import CONV_A, SESSION, FakeHost, MemoryStore, Transcript, feed_for

import src.core.session_delivery.one_shot  # noqa: F401


class Rig:

    def __init__(self, folder: Path) -> None:
        self.transcript = Transcript(folder, CONV_A)
        self.transcript.human("an older prompt")
        self.transcript.reply("an older answer")
        self.store, self.host, self.notified = MemoryStore(), FakeHost(), []
        self.service = ChatService(self.store, feed_for(self.transcript), self.host, self.notified.append)
        self.service.outbox.wake = lambda key: None

    def run(self, step: Callable[[], Awaitable[Any]]) -> Any:
        return asyncio.run(step())

    def row(self, row_id: str) -> Any:
        return self.store.get(row_id)

    def settle(self) -> None:
        self.run(lambda: receipts.reconcile(self.service._deps, SESSION))


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    return Rig(tmp_path)


def _send_and_drain(rig: Rig, text: str) -> Any:
    async def go() -> Any:
        row = await rig.service.send(SESSION, text)
        await rig.service.drain(SESSION)
        return rig.row(row["id"])
    return rig.run(go)


def test_a_send_is_pasted_marked_and_follows_the_transcript_to_answered(rig: Rig) -> None:
    row = _send_and_drain(rig, "yes please")
    assert row["state"] == states.SUBMITTED and rig.host.adapter.sent == ["yes please"]
    assert row["after"] == rig.transcript.path.stat().st_size and row["conv"] == CONV_A
    rig.transcript.human("yes please")
    rig.transcript.reply("on it")
    rig.settle()
    assert rig.row(row["id"])["state"] == states.ANSWERED


@pytest.mark.parametrize("text,code,status", [("/clear", "command_not_supported", 422), ("  ! ls", "command_not_supported", 422),
                                              ("# note", "command_not_supported", 422), ("   ", "body_empty", 422)])
def test_bodies_that_can_never_be_confirmed_make_no_row(rig: Rig, text: str, code: str, status: int) -> None:
    with pytest.raises(ChatRefused) as refused:
        rig.run(lambda: rig.service.send(SESSION, text))
    assert refused.value.code == code and routes.status_of(code) == status and rig.store.rows == {}


def test_an_at_path_is_allowed_and_codex_is_read_only(rig: Rig) -> None:
    assert rig.run(lambda: rig.service.send(SESSION, "@src/app.py look"))["state"] == states.QUEUED
    rig.host.family = "codex"
    with pytest.raises(ChatRefused) as refused:
        rig.run(lambda: rig.service.send(SESSION, "hello"))
    assert refused.value.code == "codex_read_only"


def test_the_feature_switch_off_refuses_every_entry(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "switch_on", lambda: False)
    for call in (lambda: rig.service.send(SESSION, "hi"), lambda: rig.service.rows(SESSION), lambda: rig.service.leave_it("cr_1"),
                 lambda: rig.service.send_it("cr_1"), lambda: rig.service.send_again("cr_1")):
        with pytest.raises(ChatRefused) as refused:
            rig.run(call)
        assert refused.value.code == "chat_off" and routes.status_of(refused.value.code) == 409
    assert rig.store.rows == {} and rig.host.adapter.sent == []


def _refusal(code: str) -> port.DeliveryRefused:
    return port.DeliveryRefused("tmux", code, code, "ses_1")


@pytest.mark.parametrize("code,state,reason,stop", [
    ("pane_dialog_open", states.QUEUED, "pane_dialog_open", None),
    ("input_box_busy", states.QUEUED, "input_box_busy", None),
    ("returned_to_box", states.RETURNED_TO_BOX, "returned_to_box", None),
    ("delivery_uncertain", states.UNCERTAIN, "delivery_uncertain", STOP_BEFORE_ENTER),
    ("paste_not_submitted", states.UNCERTAIN, "paste_not_submitted", STOP_NOT_SUBMITTED),
    ("body_has_escape", states.FAILED, "tmux.body_has_escape", None)])
def test_each_refusal_makes_the_row_what_the_code_table_says(rig: Rig, code: str, state: str, reason: str, stop: Any) -> None:
    rig.host.adapter.plan = [_refusal(code)]
    row = _send_and_drain(rig, "hello")
    assert (row["state"], row["reason"], row["stop_kind"]) == (state, reason, stop)


def test_a_transport_error_after_the_paste_is_uncertain_and_never_retried(rig: Rig) -> None:
    rig.host.adapter.plan = [RuntimeError("tmux failed")]
    row = _send_and_drain(rig, "hello")
    assert (row["state"], row["stop_kind"]) == (states.UNCERTAIN, STOP_UNKNOWN)
    rig.run(lambda: rig.service.drain(SESSION))
    assert rig.host.adapter.sent == ["hello"]


def test_a_held_row_goes_when_the_next_trigger_drains_it(rig: Rig) -> None:
    rig.host.adapter.plan = [_refusal("pane_dialog_open"), None]
    row = _send_and_drain(rig, "hello")
    assert row["state"] == states.QUEUED
    rig.run(lambda: rig.service.drain(SESSION))
    assert rig.row(row["id"])["state"] == states.SUBMITTED and rig.host.adapter.sent == ["hello", "hello"]


def test_an_asleep_session_is_woken_then_the_row_is_pasted(rig: Rig) -> None:
    rig.host.target_now = type(rig.host.target_now)("ses_1", asleep=True, dead=False)
    assert _send_and_drain(rig, "wake up")["state"] == states.SUBMITTED and rig.host.woken == [SESSION]
    rig.transcript.human("wake up")
    rig.host.target_now = None
    held = _send_and_drain(rig, "nobody home")
    assert (held["state"], held["reason"]) == (states.QUEUED, "session_not_running")
    rig.host.exists = False
    gone = _send_and_drain(rig, "deleted")
    assert (gone["state"], gone["reason"]) == (states.FAILED, "session_deleted")


def _stopped(rig: Rig) -> Any:
    rig.host.adapter.plan = [_refusal("delivery_uncertain")]
    row = _send_and_drain(rig, "stopped text")
    rig.settle()
    return rig.row(row["id"])


def test_a_stopped_send_with_no_record_offers_send_it_and_a_late_record_withdraws_it(rig: Rig) -> None:
    row = _stopped(rig)
    assert (row["state"], row["offer"]) == (states.UNCERTAIN, OFFER_SEND_IT)
    rig.transcript.human("stopped text")
    rig.settle()
    after = rig.row(row["id"])
    assert (after["state"], after["offer"]) == (states.DELIVERED, None)


def test_the_offer_needs_a_stop_that_leaves_text_in_the_box(rig: Rig) -> None:
    rig.host.adapter.plan = [RuntimeError("boom")]
    row = _send_and_drain(rig, "who knows")
    rig.settle()
    assert rig.row(row["id"])["offer"] is None


def test_send_it_is_refused_until_a_pane_writer_exists_and_never_presses_after_a_record(rig: Rig) -> None:
    row = _stopped(rig)
    with pytest.raises(ChatRefused) as refused:
        rig.run(lambda: rig.service.send_it(row["id"]))
    assert refused.value.code == "send_it_unavailable"
    rig.transcript.human("stopped text")
    answered = rig.run(lambda: rig.service.send_it(row["id"]))
    assert answered["state"] == states.DELIVERED


def test_leave_it_clears_the_offer_but_late_evidence_still_binds(rig: Rig) -> None:
    row = _stopped(rig)
    left = rig.run(lambda: rig.service.leave_it(row["id"]))
    assert (left["state"], left["offer"], left["reason"]) == (states.UNCERTAIN, None, "left_alone")
    rig.settle()
    assert rig.row(row["id"])["offer"] is None
    rig.transcript.human("stopped text")
    rig.settle()
    assert rig.row(row["id"])["state"] == states.DELIVERED
    with pytest.raises(ChatRefused):
        rig.run(lambda: rig.service.leave_it(row["id"]))


def test_send_again_makes_a_new_row_only_from_uncertain_or_failed(rig: Rig) -> None:
    working = _send_and_drain(rig, "still going")
    with pytest.raises(ChatRefused) as refused:
        rig.run(lambda: rig.service.send_again(working["id"]))
    assert refused.value.code == "already_sent"
    rig.transcript.human("still going")
    row = _stopped(rig)
    rig.host.box = True
    with pytest.raises(ChatRefused) as boxed:
        rig.run(lambda: rig.service.send_again(row["id"]))
    assert boxed.value.code == "box_holds_body"
    rig.host.box = False
    fresh = rig.run(lambda: rig.service.send_again(row["id"]))
    assert (fresh["state"], fresh["replaces"], fresh["body"]) == (states.QUEUED, row["id"], "stopped text")
    assert rig.row(row["id"])["state"] == states.SUPERSEDED


def test_send_again_is_refused_when_the_transcript_shows_it_was_sent(rig: Rig) -> None:
    row = _stopped(rig)
    rig.transcript.human("stopped text")
    with pytest.raises(ChatRefused) as refused:
        rig.run(lambda: rig.service.send_again(row["id"]))
    assert refused.value.code == "already_sent" and len(rig.store.rows) == 1


def test_a_row_found_sending_after_a_restart_is_uncertain(rig: Rig) -> None:
    stored = rig.store.insert({"id": "cr_boot", "session_uuid": SESSION, "body": "mid paste", "state": states.SENDING})
    kicked: List[str] = []
    rig.service.kick = lambda session, edge=True: kicked.append(session)  # type: ignore[method-assign,assignment]
    rig.run(rig.service.start)
    if rig.service._unsubscribe is not None:
        rig.service._unsubscribe()
    row = rig.row(stored["id"])
    assert (row["state"], row["reason"], row["stop_kind"]) == (states.UNCERTAIN, "restart_during_send", STOP_UNKNOWN)


def test_the_transcript_hook_wakes_only_sessions_the_chat_follows(rig: Rig) -> None:
    kicked: List[str] = []
    rig.service.kick = lambda session, edge=True: kicked.append(session)  # type: ignore[method-assign,assignment]
    rig.service.active.add(SESSION)

    def batch(session: Any, file_key: str) -> Any:
        return type("B", (), {"session_uuid": session, "file_key": file_key, "events": ()})()
    rig.service._on_batch(batch(SESSION, "main"))
    rig.service._on_batch(batch(SESSION, "agent-1"))
    rig.service._on_batch(batch("other", "main"))
    assert kicked == [SESSION]


def test_a_paste_failed_refusal_is_uncertain_not_failed(rig: Rig) -> None:
    rig.host.adapter.plan = [_refusal("session_paste_failed")]
    row = _send_and_drain(rig, "hello")
    assert (row["state"], row["stop_kind"]) == (states.UNCERTAIN, STOP_UNKNOWN)


def test_two_taps_of_send_again_make_one_new_row(rig: Rig) -> None:
    row = _stopped(rig)
    rig.host.box = False

    async def both() -> list:
        return await asyncio.gather(rig.service.send_again(row["id"]), rig.service.send_again(row["id"]), return_exceptions=True)
    results = rig.run(both)
    assert sum(1 for r in results if isinstance(r, dict)) == 1 and sum(1 for r in results if isinstance(r, ChatRefused)) == 1
    assert len([r for r in rig.store.rows.values() if r["replaces"] == row["id"]]) == 1


def test_reading_the_rows_schedules_a_pass_that_wakes_a_held_row(rig: Rig) -> None:
    woken: List[str] = []
    rig.service.outbox.wake = woken.append  # type: ignore[method-assign]
    rig.store.insert({"id": "cr_held", "session_uuid": SESSION, "body": "held", "state": states.QUEUED, "reason": "pane_dialog_open"})

    async def go() -> None:
        await rig.service.rows(SESSION)
        assert woken == []
        await asyncio.gather(*[t for t in asyncio.all_tasks() if t is not asyncio.current_task()])
    rig.run(go)
    assert woken == [SESSION]


def test_reading_a_quiet_chat_starts_no_drain(rig: Rig) -> None:
    woken: List[str] = []
    rig.service.outbox.wake = woken.append  # type: ignore[method-assign]

    async def go() -> None:
        await rig.service.rows(SESSION)
        await asyncio.gather(*[t for t in asyncio.all_tasks() if t is not asyncio.current_task()])
    rig.run(go)
    assert woken == []


def test_a_repeated_client_id_answers_the_same_row_and_queues_nothing_new(rig: Rig) -> None:
    first = rig.run(lambda: rig.service.send(SESSION, "yes", "m-1"))
    again = rig.run(lambda: rig.service.send(SESSION, "yes", "m-1"))
    assert again["id"] == first["id"] and len(rig.store.for_session(SESSION)) == 1 and again["client_id"] == "m-1"
    assert len(rig.notified) == 1
    other = rig.run(lambda: rig.service.send(SESSION, "yes", "m-2"))
    plain = rig.run(lambda: rig.service.send(SESSION, "yes"))
    assert len({first["id"], other["id"], plain["id"]}) == 3


@pytest.mark.parametrize("bad", ["", "x" * 65, "has space", "a/b", "caf\u00e9"])
def test_a_bad_client_id_is_refused_before_a_row_exists(rig: Rig, bad: str) -> None:
    with pytest.raises(ChatRefused) as refused:
        rig.run(lambda: rig.service.send(SESSION, "yes", bad))
    assert refused.value.code == "client_id_invalid" and routes.status_of(refused.value.code) == 422
    assert rig.store.for_session(SESSION) == []


def test_send_again_is_a_new_row_the_client_id_guard_does_not_block(rig: Rig) -> None:
    row = rig.run(lambda: rig.service.send(SESSION, "yes", "m-1"))
    rig.store.update(row["id"], state=states.FAILED, reason="x")
    new = rig.run(lambda: rig.service.send_again(row["id"]))
    assert new["id"] != row["id"] and new["state"] == states.QUEUED and new["replaces"] == row["id"] and new["client_id"] is None
