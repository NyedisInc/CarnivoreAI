
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from structlog.testing import capture_logs

from src.api import session_rotate_routes as routes
from src.core.account_switch import continue_ready
from src.core.db import db_path_for
from src.core.lineage import constants as lineage_const
from src.core.lineage import graph as lineage_graph
from src.core.session_rotate import extract as extract_mod
from src.core.session_rotate import handoff as handoff_mod
from src.core.session_rotate import hold as rotation_hold
from src.core.session_rotate import journal as journal_mod
from src.core.session_rotate import live_ports
from src.core.session_rotate.jobs import JobStore
from src.core.session_rotate.live_ports import LivePorts, ROTATION_SETTLE_S
from src.core.session_rotate.machine import RotateRequest, preflight, run_rotation
from src.core.session_rotate.model import (
    CODE_HANDOFF_EMPTY,
    CODE_IN_PROGRESS,
    CODE_SHUTTING_DOWN,
    JOB_FAILED,
    JOB_SUCCEEDED,
    MODE_FAST,
    MODE_FULL,
    RotateError,
    RotateTimings,
    STEP_CLEAR,
    STEP_TURN_END,
)
from src.core.session_rotate.ports import SEND_CLEAR, SEND_HANDOFF_ASK, SEND_POINTER, SessionFacts
from src.core.sessions.guarded_paste import GateOptions
from tests.python.session_rotate.fakes import FAST, VALID_HANDOFF_TEXT, FakeClock, FakeSession




def test_jobstore_trim_cleans_active_and_never_raises_keyerror():
    store = JobStore(max_jobs=3)
    for i in range(6):
        job = store.open_job(f"ses_{i}", f"carnivore_{i}", "ok", float(i))
        job.status = JOB_SUCCEEDED
    assert "carnivore_0" not in store.active
    reopened = store.open_job("ses_0", "carnivore_0", "ok", 10.0)
    assert reopened.lock_key == "carnivore_0"
    assert store.active["carnivore_0"] == reopened.job_id

    store.active["carnivore_ghost"] = "nonexistent-job-id"
    ghost_job = store.open_job("ses_ghost", "carnivore_ghost", "ok", 11.0)
    assert store.active["carnivore_ghost"] == ghost_job.job_id


def test_jobstore_launch_honors_hold_acquire_refusal(tmp_path):
    clock = FakeClock()
    session = FakeSession(working_dir=tmp_path, clock=clock)
    store = JobStore()
    assert rotation_hold.acquire("carnivore_fake", "other-job-999")
    try:
        async def go():
            with pytest.raises(HTTPException) as caught:
                await routes.start_rotation(
                    None, "ses_fake", routes.RotateBody(), store=store, ports=session, timings=FAST, clock=clock.clock()
                )
            return caught.value

        exc = asyncio.run(go())
        assert exc.status_code == 409
        assert exc.detail["code"] == CODE_IN_PROGRESS
        assert "carnivore_fake" not in store.active
    finally:
        rotation_hold.release("carnivore_fake", "other-job-999")




def test_inflight_journal_write_before_clear_and_delete_on_finish(tmp_path):
    clock = FakeClock()
    session = FakeSession(working_dir=tmp_path, clock=clock)
    state_dir = tmp_path / "state"

    async def write_inflight(rec):
        journal_mod.write_record(rec, state_dir=state_dir)
        session.inflight_written.append(rec)

    async def delete_inflight(job_id):
        journal_mod.delete_record(job_id, state_dir=state_dir)
        session.inflight_deleted.append(job_id)

    seen_on_disk_during_clear = []
    orig_send = session.send

    async def spy_send(text, *, mode=SEND_HANDOFF_ASK):
        if text == "/clear":
            seen_on_disk_during_clear.extend(journal_mod.list_records(state_dir))
        await orig_send(text, mode=mode)

    session.write_inflight = write_inflight  # type: ignore[method-assign]
    session.delete_inflight = delete_inflight  # type: ignore[method-assign]
    session.send = spy_send  # type: ignore[method-assign]

    async def go():
        plan = await preflight(session, RotateRequest(mode=MODE_FAST), FAST, clock.clock())
        job = JobStore().open_job("ses_fake", "carnivore_fake", "ok", clock.t)
        return await run_rotation(session, job, plan, FAST, clock.clock())

    job = asyncio.run(go())
    assert job.status == JOB_SUCCEEDED
    assert len(seen_on_disk_during_clear) == 1
    assert seen_on_disk_during_clear[0].job_id == job.job_id
    assert seen_on_disk_during_clear[0].tmux_name == "carnivore_fake"
    assert seen_on_disk_during_clear[0].old_conversation_id == "old-conv-0000"
    assert journal_mod.list_records(state_dir) == []
    assert session.inflight_deleted == [job.job_id]


def test_inflight_journal_preserved_if_cancelled_after_clear(tmp_path):
    clock = FakeClock()
    session = FakeSession(working_dir=tmp_path, clock=clock, clear_moves_id=False)
    state_dir = tmp_path / "state"

    async def write_inflight(rec):
        journal_mod.write_record(rec, state_dir=state_dir)

    async def delete_inflight(job_id):
        journal_mod.delete_record(job_id, state_dir=state_dir)

    async def cancel_on_rebind():
        if session.sent and "/clear" in session.sent:
            raise asyncio.CancelledError()
        return session.conversation

    session.write_inflight = write_inflight  # type: ignore[method-assign]
    session.delete_inflight = delete_inflight  # type: ignore[method-assign]
    session.conversation_id = cancel_on_rebind  # type: ignore[method-assign]

    async def go():
        plan = await preflight(session, RotateRequest(mode=MODE_FAST), FAST, clock.clock())
        job = JobStore().open_job("ses_fake", "carnivore_fake", "ok", clock.t)
        with pytest.raises(asyncio.CancelledError):
            await run_rotation(session, job, plan, FAST, clock.clock())
        return job

    job = asyncio.run(go())
    leftover = journal_mod.list_records(state_dir)
    assert len(leftover) == 1 and leftover[0].job_id == job.job_id


def test_shutdown_refuses_clear_and_writes_no_journal(tmp_path):
    clock = FakeClock()
    session = FakeSession(working_dir=tmp_path, clock=clock, shutting_down=True)

    async def go():
        plan = await preflight(session, RotateRequest(mode=MODE_FAST), FAST, clock.clock())
        job = JobStore().open_job("ses_fake", "carnivore_fake", "ok", clock.t)
        return await run_rotation(session, job, plan, FAST, clock.clock())

    job = asyncio.run(go())
    assert (job.status, job.failed_step, job.code) == (JOB_FAILED, STEP_CLEAR, CODE_SHUTTING_DOWN)
    assert "/clear" not in session.sent
    assert session.inflight_written == []
    assert not job.cleared


def test_boot_recovery_sends_fallback_for_live_pane_and_skips_dead_pane(tmp_path):
    state_dir = tmp_path / "state"
    live_rec = journal_mod.InflightRecord(
        job_id="joblive1",
        session_id="ses_live",
        tmux_name="carnivore_live",
        session_uuid="uuid-live",
        handoff_path=str(tmp_path / "h1.md"),
        old_conversation_id="conv-old-live",
        old_transcript="/transcripts/conv-old-live.jsonl",
        marker="rotation joblive1",
        started_at=100.0,
    )
    dead_rec = journal_mod.InflightRecord(
        job_id="jobdead2",
        session_id="ses_dead",
        tmux_name="carnivore_dead",
        session_uuid="uuid-dead",
        handoff_path=str(tmp_path / "h2.md"),
        old_conversation_id="conv-old-dead",
        old_transcript=None,
        marker="rotation jobdead2",
        started_at=101.0,
    )
    journal_mod.write_record(live_rec, state_dir=state_dir)
    journal_mod.write_record(dead_rec, state_dir=state_dir)

    clock = FakeClock()
    live_fake = FakeSession(working_dir=tmp_path, clock=clock, live=True)
    dead_fake = FakeSession(working_dir=tmp_path, clock=clock, live=False)
    by_target = {"carnivore_live": live_fake, "carnivore_dead": dead_fake}

    app_state = SimpleNamespace(session_manager=SimpleNamespace(_boot_readopt_task=None))
    outcomes = asyncio.run(
        journal_mod.recover_inflight_at_boot(
            app_state,
            state_dir=state_dir,
            ports_factory=lambda _state, target: by_target[target],
            retry_sleep_s=0.0,
        )
    )
    assert "joblive1:fallback_sent" in outcomes
    assert "jobdead2:pane_not_live" in outcomes
    assert len(live_fake.notices) == 1 and "interrupted by a server restart" in live_fake.notices[0]
    assert len(live_fake.send_modes) == 1
    assert live_fake.send_modes[0][0] == SEND_POINTER
    assert "conv-old-live" in live_fake.send_modes[0][1]
    assert len(dead_fake.notices) == 1
    assert dead_fake.sent == []
    assert journal_mod.list_records(state_dir) == []




def test_min_handoff_bytes_refused_and_idempotent_append_previous(tmp_path):
    tiny = tmp_path / "tiny.md"
    tiny.write_text("x")
    now = 1_800_000_000.0
    os.utime(tiny, (now, now))
    with pytest.raises(RotateError) as caught:
        handoff_mod.check_file(tiny, now - 10)
    assert caught.value.code == CODE_HANDOFF_EMPTY
    assert str(handoff_mod.MIN_HANDOFF_BYTES) in caught.value.message

    just_under = tmp_path / "under.md"
    just_under.write_text("a" * (handoff_mod.MIN_HANDOFF_BYTES - 1))
    os.utime(just_under, (now, now))
    with pytest.raises(RotateError) as caught2:
        handoff_mod.check_file(just_under, now - 10)
    assert caught2.value.code == CODE_HANDOFF_EMPTY

    valid = tmp_path / "valid.md"
    valid.write_text(VALID_HANDOFF_TEXT)
    os.utime(valid, (now, now))
    handoff_mod.check_file(valid, now - 10)

    transcript = Path("/transcripts/conv-abc.jsonl")
    handoff_mod.append_previous(valid, "conv-abc", transcript)
    first_pass = valid.read_text()
    handoff_mod.append_previous(valid, "conv-abc", transcript)
    second_pass = valid.read_text()
    assert first_pass == second_pass
    assert second_pass.count("## Previous conversation") == 1
    assert 'conversation_search(q="...", conversation_id="conv-abc")' in second_pass
    assert "rg --max-columns 400" in second_pass
    assert "backup vault" in second_pass




def test_live_ports_send_modes_settle_and_watcher_poke(monkeypatch):
    assert continue_ready.SETTLE_SECONDS == 3.0
    assert ROTATION_SETTLE_S == 0.5
    timings = RotateTimings()
    assert timings.rebind_wait_s == 75.0
    assert timings.fast_poll_s == 0.25
    assert timings.poll_s == 1.0

    pokes = []
    seen_opts = []
    seen_settle = []

    class _Mgr:
        async def get_session_info(self, _sid):
            return SimpleNamespace(
                agent_family="claude",
                activity_status="idle",
                tmux_session="carnivore_real",
                session_uuid="uuid-r",
                session=SimpleNamespace(id="ses_r", working_dir="/work", tmux_created_epoch=1700000000),
            )

        def claude_uuid_for_tmux_name(self, _name):
            return "conv-r"

    async def fake_paste(_state, _sid, _text, opts: GateOptions):
        seen_opts.append(opts)

    async def fake_nothing_running(*_a):
        return True

    async def fake_settle(_mgr, _info, *, settle=3.0, **_k):
        seen_settle.append(settle)
        return True

    monkeypatch.setattr(live_ports.guarded_paste, "paste_through_gates", fake_paste)
    monkeypatch.setattr(live_ports, "nothing_running", fake_nothing_running)
    monkeypatch.setattr(live_ports, "settled_at_empty_prompt", fake_settle)

    state = SimpleNamespace(
        session_manager=_Mgr(),
        attention_watcher=SimpleNamespace(poke=pokes.append),
        shutting_down=False,
    )
    ports = LivePorts(state, "ses_r")
    ports.bind_job("job-42")

    asyncio.run(ports.send("/clear", mode=SEND_CLEAR))
    asyncio.run(ports.send("[rot] go", mode=SEND_POINTER))
    asyncio.run(ports.send("Write a handoff", mode=SEND_HANDOFF_ASK))
    assert asyncio.run(ports.confirm_quiet_now()) is True
    asyncio.run(ports.poke_watcher())

    clear_opt, ptr_opt, ask_opt = seen_opts
    assert clear_opt.require_empty_input is True and clear_opt.rotation_continue is False and clear_opt.rotation_job == "job-42"
    assert ptr_opt.rotation_continue is True and ptr_opt.require_empty_input is False and ptr_opt.rotation_job == "job-42"
    assert ask_opt.require_empty_input is False and ask_opt.rotation_continue is False
    assert seen_settle == [0.5]
    assert pokes == ["carnivore_real@1700000000"]




def _seed_test_db(state_dir: Path, session_uuid: str, old_conv: str) -> None:
    db_file = db_path_for(state_dir)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file))
    try:
        conn.executescript(
            """
            CREATE TABLE work_items (
                id INTEGER PRIMARY KEY,
                title TEXT,
                text TEXT,
                state TEXT,
                deleted INTEGER DEFAULT 0,
                claude_working INTEGER DEFAULT 0,
                claude_working_by TEXT DEFAULT '',
                updated_at REAL DEFAULT 0
            );
            CREATE TABLE session_notes (
                session_uuid TEXT PRIMARY KEY,
                body TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE lineage_edges (
                parent_type TEXT NOT NULL,
                parent_id TEXT NOT NULL,
                child_type TEXT NOT NULL,
                child_id TEXT NOT NULL,
                edge_kind TEXT NOT NULL,
                link_basis TEXT NOT NULL,
                detail_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (parent_type, parent_id, child_type, child_id, edge_kind)
            );
            """
        )
        gh_secret = "ghp_" + "aB3xY9" * 6
        conn.execute(
            "INSERT INTO work_items (id, title, text, state, deleted, claude_working, claude_working_by, updated_at) "
            "VALUES (?, ?, ?, ?, 0, 1, ?, 100.0)",
            (42, f"Ship rotation upgrade (token {gh_secret})", "full body", "open", session_uuid),
        )
        conn.execute(
            "INSERT INTO work_items (id, title, text, state, deleted, claude_working, claude_working_by, updated_at) "
            "VALUES (?, ?, ?, ?, 0, 1, ?, 101.0)",
            (99, "Other session claim", "other", "open", "other-session-uuid"),
        )
        conn.execute(
            "INSERT INTO session_notes (session_uuid, body, revision, updated_at) VALUES (?, ?, 1, '2026-12-18T00:00:00Z')",
            (session_uuid, "Remember: keep SETTLE_SECONDS untouched!"),
        )
        lineage_graph.add_edge(
            conn,
            lineage_const.NODE_CONVERSATION,
            "ancestor-conv-0001",
            lineage_const.NODE_SESSION,
            session_uuid,
            lineage_const.KIND_CLEAR,
            created_at="2026-12-17T10:00:00Z",
        )
        conn.commit()
    finally:
        conn.close()


def _init_git_repo(repo_dir: Path) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "-b", "feat-test"], cwd=repo_dir, check=True, capture_output=True, env=env)
    (repo_dir / "README.md").write_text("hello\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True, env=env)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo_dir, check=True, capture_output=True, env=env)
    (repo_dir / "README.md").write_text("hello modified\n")


def test_extract_handoff_from_large_jsonl_with_compaction_db_git_and_secret_redaction(tmp_path):
    work = tmp_path / "repo"
    work.mkdir()
    _init_git_repo(work)
    state_dir = tmp_path / "state"
    session_uuid = "sess-uuid-42"
    old_conv = "conv-huge-1"
    _seed_test_db(state_dir, session_uuid, old_conv)

    gh_secret = "ghp_" + "aB3xY9" * 6
    aws_secret = "AKIA" + "0123456789ABCDEF"

    transcript = tmp_path / f"{old_conv}.jsonl"
    with transcript.open("wb") as handle:
        head_rec = {
            "type": "user",
            "timestamp": "2026-12-18T12:00:00Z",
            "message": {"role": "user", "content": f"Build the rotation upgrade cleanly without leaking {aws_secret}."},
        }
        handle.write((json.dumps(head_rec) + "\n").encode())
        filler_line = (json.dumps({"type": "progress", "payload": "z" * 4000}) + "\n").encode()
        for _ in range(750):
            handle.write(filler_line)
        compact_rec = {
            "type": "user",
            "isCompactSummary": True,
            "message": {"role": "user", "content": f"Compaction summary: P0 fixes done, secret {gh_secret} must be scrubbed."},
        }
        handle.write((json.dumps(compact_rec) + "\n").encode())
        tool_rec = {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "tu1", "name": "Edit", "input": {"file_path": "/work/src/core/session_rotate/machine.py"}},
                    {"type": "tool_use", "id": "tu2", "name": "Write", "input": {"path": "/work/src/core/session_rotate/extract.py"}},
                ],
            },
        }
        handle.write((json.dumps(tool_rec) + "\n").encode())
        recent_user = {
            "type": "user",
            "message": {"role": "user", "content": "Run scoped tests next and verify journal recovery."},
        }
        recent_asst = {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": f"On it! Checked key {gh_secret} and wrote journal.py."}]},
        }
        handle.write((json.dumps(recent_user) + "\n").encode())
        handle.write((json.dumps(recent_asst) + "\n").encode())

    out = work / ".claude" / "handoff-rotation-test.md"
    ctx = extract_mod.write_fast_handoff(
        out,
        working_dir=str(work),
        transcript_path=transcript,
        conversation_id=old_conv,
        session_id="ses_42",
        session_uuid=session_uuid,
        tmux_name="carnivore_42",
        state_dir=state_dir,
    )
    text = out.read_text(encoding="utf-8")

    assert len(text.encode("utf-8")) >= handoff_mod.MIN_HANDOFF_BYTES
    assert "Build the rotation upgrade cleanly" in text
    assert "Compaction summary: P0 fixes done" in text
    assert "Item #42 [open]: Ship rotation upgrade" in text
    assert "Item #99" not in text
    assert "Remember: keep SETTLE_SECONDS untouched!" in text
    assert "feat-test" in text and "initial commit" in text and "README.md" in text
    assert "/work/src/core/session_rotate/machine.py" in text
    assert "/work/src/core/session_rotate/extract.py" in text
    assert "Run scoped tests next and verify journal recovery." in text
    assert "ancestor-conv-0001" in text
    assert len(ctx.working_items) == 1 and ctx.working_items[0].item_id == 42

    assert gh_secret not in text
    assert aws_secret not in text
    assert "****" in text




def test_fast_mode_skips_handoff_ask_and_turn_end_and_logs_step_seconds(tmp_path):
    clock = FakeClock()
    session = FakeSession(working_dir=tmp_path, clock=clock)

    with capture_logs() as logs:
        async def go():
            plan = await preflight(session, RotateRequest(mode=MODE_FAST), FAST, clock.clock())
            assert plan.extract_server is True and plan.ask_session is False
            job = JobStore().open_job("ses_fake", "carnivore_fake", "ok", clock.t)
            return await run_rotation(session, job, plan, FAST, clock.clock())

        job = asyncio.run(go())

    assert job.status == JOB_SUCCEEDED
    step_names = [s.name for s in job.steps]
    assert STEP_TURN_END not in step_names
    assert step_names == ["preflight", "handoff", "record_conversation", "quiet_check", "clear", "rebind", "pointer_prompt", "verify"]
    assert not any(t.startswith("Write a handoff file") for t in session.sent)
    assert session.send_modes[0] == (SEND_CLEAR, "/clear")
    assert session.send_modes[1][0] == SEND_POINTER
    assert session.watcher_pokes == 1
    pointer_text = session.send_modes[1][1]
    assert 'conversation_search(q="...", conversation_id="old-conv-0000")' in pointer_text
    assert "rg --max-columns 400" in pointer_text
    assert "backup vault" in pointer_text
    done_logs = [e for e in logs if e.get("event") == "session_rotate_done"]
    assert len(done_logs) == 1
    assert "step_seconds" in done_logs[0]
    assert set(done_logs[0]["step_seconds"].keys()) == set(step_names)


def test_full_mode_asks_model_runs_turn_end_and_appends_grounding(tmp_path):
    clock = FakeClock()
    session = FakeSession(working_dir=tmp_path, clock=clock)
    state_dir = tmp_path / "state"
    _seed_test_db(state_dir, "sess-uuid-fake", "old-conv-0000")
    session.state_dir = lambda: state_dir  # type: ignore[method-assign]

    async def go():
        plan = await preflight(session, RotateRequest(mode=MODE_FULL), FAST, clock.clock())
        assert plan.ask_session is True and plan.extract_server is False
        job = JobStore().open_job("ses_fake", "carnivore_fake", "ok", clock.t)
        return await run_rotation(session, job, plan, FAST, clock.clock())

    job = asyncio.run(go())
    assert job.status == JOB_SUCCEEDED
    assert STEP_TURN_END in [s.name for s in job.steps]
    assert session.send_modes[0][0] == SEND_HANDOFF_ASK
    assert session.send_modes[1] == (SEND_CLEAR, "/clear")
    assert session.send_modes[2][0] == SEND_POINTER
    text = Path(job.handoff_path).read_text(encoding="utf-8")
    assert extract_mod.GROUNDING_HEADING in text
    assert "Item #42 [open]: Ship rotation upgrade" in text
    assert "ancestor-conv-0001" in text
    assert f"{handoff_mod.PREVIOUS_ID_LABEL} old-conv-0000" in text


def test_failed_rotation_logs_step_seconds(tmp_path):
    clock = FakeClock()
    session = FakeSession(working_dir=tmp_path, clock=clock, clear_moves_id=False)

    with capture_logs() as logs:
        async def go():
            plan = await preflight(session, RotateRequest(mode=MODE_FAST), FAST, clock.clock())
            job = JobStore().open_job("ses_fake", "carnivore_fake", "ok", clock.t)
            return await run_rotation(session, job, plan, FAST, clock.clock())

        job = asyncio.run(go())

    assert job.status == JOB_FAILED
    fail_logs = [e for e in logs if e.get("event") == "session_rotate_failed"]
    assert len(fail_logs) == 1
    assert "step_seconds" in fail_logs[0]
    assert "rebind" in fail_logs[0]["step_seconds"]
