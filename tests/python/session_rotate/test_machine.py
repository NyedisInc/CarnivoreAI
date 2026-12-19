
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from src.core.session_rotate import handoff as handoff_mod
from src.core.session_rotate.jobs import JobStore
from src.core.session_rotate.machine import RotateRequest, preflight, run_rotation
from src.core.session_rotate.model import (
    JOB_FAILED, JOB_SUCCEEDED, RotateError, STEP_CLEAR, STEP_HANDOFF, STEP_PREFLIGHT, STEP_QUIET, STEP_REBIND, STEP_VERIFY,
)
from tests.python.session_rotate.fakes import FAST, VALID_HANDOFF_TEXT, FakeClock, FakeSession


def _world(tmp_path: Path, **kw) -> tuple:
    clock = FakeClock()
    return FakeSession(working_dir=tmp_path, clock=clock, **kw), clock


def _rotate(session: FakeSession, clock: FakeClock, request: RotateRequest = RotateRequest()):
    async def go():
        plan = await preflight(session, request, FAST, clock.clock())
        job = JobStore().open_job("ses_fake", "carnivore_fake", "ok", clock.t)
        return await run_rotation(session, job, plan, FAST, clock.clock())
    return asyncio.run(go())


def _refusal(session: FakeSession, clock: FakeClock, request: RotateRequest = RotateRequest()) -> RotateError:
    with pytest.raises(RotateError) as caught:
        asyncio.run(preflight(session, request, FAST, clock.clock()))
    return caught.value


def test_refuses_a_busy_session_at_preflight_and_sends_nothing(tmp_path):
    session, clock = _world(tmp_path, busy=True)
    err = _refusal(session, clock)
    assert (err.step, err.code) == (STEP_PREFLIGHT, "session_busy")
    assert session.sent == []


@pytest.mark.parametrize("field, value, code", [("family", "codex", "not_claude"), ("live", False, "session_not_live"),
                                                ("remote", True, "remote_host")])
def test_refuses_what_is_not_a_live_local_claude(tmp_path, field, value, code):
    session, clock = _world(tmp_path, **{field: value})
    assert _refusal(session, clock).code == code


def test_refuses_a_named_handoff_that_is_missing_empty_stale_or_outside(tmp_path):
    session, clock = _world(tmp_path)
    assert _refusal(session, clock, RotateRequest(".claude/none.md")).code == "handoff_missing"
    empty = tmp_path / "empty.md"
    empty.write_text("")
    assert _refusal(session, clock, RotateRequest("empty.md")).code == "handoff_empty"
    stale = tmp_path / "stale.md"
    stale.write_text(VALID_HANDOFF_TEXT)
    old = clock.t - 7200
    os.utime(stale, (old, old))
    assert _refusal(session, clock, RotateRequest("stale.md")).code == "handoff_stale"
    assert _refusal(session, clock, RotateRequest("/etc/hosts")).code == "handoff_path_refused"
    assert _refusal(session, clock, RotateRequest("../up.md")).code == "handoff_path_refused"


def test_a_session_rotating_itself_must_name_its_handoff_and_skips_only_the_early_busy_read(tmp_path):
    session, clock = _world(tmp_path, busy=True)
    assert _refusal(session, clock, RotateRequest(None, True)).code == "self_rotation_needs_handoff"
    note = tmp_path / "h.md"
    note.write_text(VALID_HANDOFF_TEXT)
    os.utime(note, (clock.t, clock.t))
    plan = asyncio.run(preflight(session, RotateRequest("h.md", True), FAST, clock.clock()))
    assert plan.handoff == note.resolve() and not plan.ask_session


def test_happy_path_asks_for_the_handoff_clears_and_moves_the_id(tmp_path):
    session, clock = _world(tmp_path)
    job = _rotate(session, clock, RotateRequest(mode="full"))
    assert job.status == JOB_SUCCEEDED, (job.failed_step, job.message)
    assert (job.old_conversation_id, job.new_conversation_id) == ("old-conv-0000", "new-conv-1111")
    assert [s.name for s in job.steps] == ["preflight", "handoff", "turn_end", "record_conversation", "quiet_check", "clear",
                                           "rebind", "pointer_prompt", "verify"]
    assert all(s.ok for s in job.steps)
    assert session.sent[1] == "/clear" and session.sent[0].startswith("Write a handoff file at ")
    text = Path(job.handoff_path).read_text()
    assert f"{handoff_mod.PREVIOUS_ID_LABEL} old-conv-0000" in text and f"{handoff_mod.OLD_FILE_LABEL} /transcripts/old-conv-0000.jsonl" in text
    assert handoff_mod.SEARCH_LINE in text
    pointer = session.sent[2]
    assert "old-conv-0000" in pointer and job.handoff_path in pointer and "Task Manager" in pointer


def test_a_named_handoff_is_used_as_is_and_the_session_is_not_asked(tmp_path):
    session, clock = _world(tmp_path)
    note = tmp_path / "mine.md"
    note.write_text("# done by hand\n\n" + VALID_HANDOFF_TEXT)
    os.utime(note, (clock.t, clock.t))
    job = _rotate(session, clock, RotateRequest("mine.md"))
    assert job.status == JOB_SUCCEEDED
    assert not any(t.startswith("Write a handoff file") for t in session.sent)
    assert "# done by hand" in note.read_text() and "Previous conversation id:" in note.read_text()


def test_the_session_never_writing_its_handoff_fails_at_the_handoff_step_and_nothing_is_cleared(tmp_path):
    session, clock = _world(tmp_path, handoff_after=None)
    job = _rotate(session, clock, RotateRequest(mode="full"))
    assert (job.status, job.failed_step, job.code) == (JOB_FAILED, STEP_HANDOFF, "timeout")
    assert "/clear" not in session.sent


def test_something_starting_before_clear_stops_at_the_quiet_check(tmp_path):
    session, clock = _world(tmp_path)
    clock.hooks.append(lambda: setattr(session, "busy", session._handoff_due is None and session._handoff_path is not None))
    job = _rotate(session, clock, RotateRequest(mode="full"))
    assert (job.status, job.failed_step, job.code) == (JOB_FAILED, STEP_QUIET, "session_busy")
    assert "/clear" not in session.sent


def test_a_conversation_id_that_never_moves_fails_at_the_rebind_step(tmp_path):
    session, clock = _world(tmp_path, clear_moves_id=False)
    job = _rotate(session, clock, RotateRequest(mode="full"))
    assert (job.status, job.failed_step, job.code) == (JOB_FAILED, STEP_REBIND, "timeout")
    assert job.steps[-1].name == STEP_REBIND and job.steps[-1].ok is False
    assert job.old_conversation_id == "old-conv-0000" and job.new_conversation_id is None
    assert job.cleared and len(session.sent) == 3
    assert "recovery" in session.sent[-1]


def test_the_pointer_prompt_is_retried_while_the_gates_say_nothing_landed(tmp_path):
    session, clock = _world(tmp_path, refuse_pointer_times=3)
    job = _rotate(session, clock)
    assert job.status == JOB_SUCCEEDED


def test_a_prompt_that_never_shows_in_the_new_conversation_fails_at_verify(tmp_path):
    session, clock = _world(tmp_path, pointer_visible=False)
    job = _rotate(session, clock)
    assert (job.failed_step, job.code) == (STEP_VERIFY, "prompt_not_taken")


def test_a_clear_the_gates_refuse_fails_at_the_clear_step(tmp_path):
    session, clock = _world(tmp_path)
    original = session.send

    async def refuse_clear(text: str) -> None:
        if text == "/clear":
            from src.core.session_rotate.ports import SendRefused
            raise SendRefused("pane_dialog_open", "a dialog is open", True)
        await original(text)

    session.send = refuse_clear  # type: ignore[method-assign]
    job = _rotate(session, clock)
    assert (job.failed_step, job.code) == (STEP_CLEAR, "send_refused")


def test_a_second_rotation_of_the_same_session_is_refused_while_one_runs():
    store = JobStore()
    store.open_job("ses_1", "carnivore_x", "ok", 1.0)
    with pytest.raises(RotateError) as caught:
        store.open_job("tmux_x", "carnivore_x", "ok", 2.0)
    assert caught.value.code == "rotate_in_progress"
    store.open_job("ses_2", "carnivore_y", "ok", 2.0)


def test_a_failure_after_clear_notifies_the_owner_and_types_a_fallback_pointer(tmp_path):
    session, clock = _world(tmp_path, clear_moves_id=False)
    job = _rotate(session, clock)
    assert job.failed_step == STEP_REBIND and job.cleared
    assert len(session.notices) == 1 and "carnivore_fake" in session.notices[0] and "rebind" in session.notices[0]
    fallback = session.sent[-1]
    assert job.handoff_path in fallback and "old-conv-0000" in fallback and "stopped at rebind" in fallback
    assert job.recovery == ["owner notified", "fallback pointer prompt sent"]


def test_a_failure_before_clear_sends_no_notice_and_no_fallback(tmp_path):
    session, clock = _world(tmp_path, handoff_after=None)
    job = _rotate(session, clock, RotateRequest(mode="full"))
    assert not job.cleared and job.recovery == [] and session.notices == []


def test_the_fresh_quiet_reading_not_the_cached_one_decides_before_clear(tmp_path):
    session, clock = _world(tmp_path)
    clock.hooks.append(lambda: setattr(session, "fresh_busy", session._handoff_path is not None and session._handoff_due is None))
    job = _rotate(session, clock, RotateRequest(mode="full"))
    assert (job.failed_step, job.code) == (STEP_QUIET, "session_busy")
    assert "/clear" not in session.sent and session.busy is False


def test_the_default_handoff_name_carries_the_time(tmp_path):
    from datetime import datetime
    first = handoff_mod.default_handoff_path("/p", datetime(2026, 12, 3, 9, 5, 7))
    second = handoff_mod.default_handoff_path("/p", datetime(2026, 12, 3, 9, 5, 8))
    assert first.name == "handoff-rotation-20261203-090507.md" and first != second


def test_the_delivery_hold_refuses_other_deliveries_and_only_the_holding_job_passes():
    import pytest as _pytest
    from src.core.session_rotate import hold
    from src.core.sessions import guarded_paste

    class Registry:
        def get_session(self, _id):
            from types import SimpleNamespace
            return SimpleNamespace(tmux_session="carnivore_held")

        def get_backend(self, _id):
            return object()

    state = type("S", (), {"services": type("V", (), {"registry": Registry()})()})()
    assert hold.acquire("carnivore_held", "job-1") and not hold.acquire("carnivore_held", "job-2")
    try:
        with _pytest.raises(guarded_paste.PasteRefused) as caught:
            asyncio.run(guarded_paste.check_through_gates(state, "ses_h", "hello"))
        assert caught.value.code == "session_rotating" and caught.value.nothing_landed
        with _pytest.raises(guarded_paste.PasteRefused) as other:
            asyncio.run(guarded_paste.check_through_gates(state, "ses_h", "hello", guarded_paste.GateOptions(rotation_job="job-2")))
        assert other.value.code == "session_rotating"
        with _pytest.raises(Exception) as own:
            asyncio.run(guarded_paste.check_through_gates(state, "ses_h", "hello", guarded_paste.GateOptions(rotation_job="job-1")))
        assert getattr(own.value, "code", "") != "session_rotating"
    finally:
        hold.release("carnivore_held", "job-1")
    assert hold.holder("carnivore_held") is None


def test_a_held_delivery_is_kept_not_dropped_by_the_crosstalk_dispatcher(monkeypatch):
    from src.core.crosstalk.delivery import dispatcher
    finished = []
    monkeypatch.setattr(dispatcher.store, "finish", lambda mid, status, why=None: finished.append((mid, status, why)))
    asyncio.run(dispatcher._refuse_delivery(None, {"id": 7}, "session_rotating", True))
    assert finished == [(7, "held", "session_rotating")]


def test_the_hold_is_taken_at_launch_and_released_when_the_job_ends_even_failed(tmp_path):
    from src.core.session_rotate import hold

    session, clock = _world(tmp_path, handoff_after=None)

    async def go():
        plan = await preflight(session, RotateRequest(mode="full"), FAST, clock.clock())
        store = JobStore()
        job = store.open_job("ses_fake", "carnivore_fake", "ok", clock.t)
        task = store.launch(session, job, plan, FAST, clock.clock())
        held_during = hold.holder("carnivore_fake")
        await task
        return held_during, job

    held_during, job = asyncio.run(go())
    assert held_during == job.job_id and job.status == JOB_FAILED and hold.holder("carnivore_fake") is None
    assert session.job_id == job.job_id


def test_the_hold_ending_wakes_held_deliveries_for_a_job_that_failed_before_clear(tmp_path):
    from src.core.session_rotate import hold

    session, clock = _world(tmp_path, handoff_after=None)
    job = _rotate_held(session, clock, RotateRequest(mode="full"))
    assert job.status == JOB_FAILED and not job.cleared
    assert session.wakes == 1 and hold.holder("carnivore_fake") is None


def test_a_successful_rotation_also_wakes_held_deliveries_once(tmp_path):
    session, clock = _world(tmp_path)
    assert _rotate_held(session, clock).status == JOB_SUCCEEDED and session.wakes == 1


def _rotate_held(session: FakeSession, clock: FakeClock, request: RotateRequest = RotateRequest()):
    async def go():
        plan = await preflight(session, request, FAST, clock.clock())
        store = JobStore()
        job = store.open_job("ses_fake", "carnivore_fake", "ok", clock.t)
        await store.launch(session, job, plan, FAST, clock.clock())
        return job
    return asyncio.run(go())


def test_every_busy_aware_sender_treats_a_rotating_session_as_busy():
    from src.core.session_delivery import bring_up
    from src.core.swarm import delivery

    assert "session_rotating" in bring_up.BUSY_CODES and "session_rotating" in delivery._BUSY


def test_the_live_adapter_wakes_the_dispatcher_with_the_receivers_key():
    from types import SimpleNamespace as NS
    from src.core.session_rotate.live_ports import LivePorts

    woken = []
    manager = NS(get_session_info=None)

    async def info(_id):
        return NS(tmux_session="carnivore_x", session_uuid="uuid-1", session=NS(id="ses_1"))

    manager.get_session_info = info
    dispatcher = NS(wake=woken.append)
    ports = LivePorts(NS(session_manager=manager, crosstalk_dispatcher=dispatcher), "ses_1")
    asyncio.run(ports.wake_held_deliveries())
    assert woken == ["uuid-1"]
    asyncio.run(LivePorts(NS(session_manager=manager), "ses_1").wake_held_deliveries())
