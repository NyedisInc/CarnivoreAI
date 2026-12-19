
from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from src.core.subagents.reader import read_subagents
from src.core.timeline import index_read, reader_shadow as rs, shadow_agent_aliases as joins, shadow_subagents as sub
from src.core.timeline.shadow_worker import ShadowWorker
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]


def _run(tmp_path: Path, records: List[Dict[str, Any]], late: tuple = (), before: Any = None) -> Dict[str, Any]:
    state, parent = support.build(tmp_path, records, late)
    if before is not None:
        before(parent)
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows)
    return _day(shadows)


def test_an_agent_messaged_after_its_end_agrees_and_is_no_declared_gap(tmp_path: Path) -> None:
    day = _run(tmp_path, support.parent_records(), late=(support.NOTICE_ID,))
    assert day["classes"] == {rs.CLASS_AGREE: 1} and day["gaps"] == {} and day["known"] == {}
    assert rs.gate_clean(day)


def test_a_task_resume_reads_as_the_run_that_is_going_now(tmp_path: Path) -> None:
    records = support.parent_records()
    records[-1:] = [support.assistant(9, [support.call("c4", "Agent")]),
                    support.result(10, "c4", isAsync=True, agentId=support.NOTICE_ID, status="async_launched"),
                    support.assistant(11, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]
    day = _run(tmp_path, records, late=(support.NOTICE_ID,))
    assert day["classes"] == {rs.CLASS_AGREE: 1} and day["gaps"] == {} and day["skips"] == {}


def test_a_workflow_agent_the_index_has_not_reached_is_a_skip_never_a_mismatch(tmp_path: Path) -> None:
    day = _run(tmp_path, support.parent_records(), before=lambda parent: support.add_workflow_agent(parent, "a4000000000000004"))
    assert day["skips"] == {"index_behind": 1} and day["classes"] == {}


def test_an_indexed_workflow_agent_is_compared_like_any_other(tmp_path: Path) -> None:
    def indexed(parent: Path) -> None:
        support.add_workflow_agent(parent, "a4000000000000004")
        support.index_agent_files(tmp_path / "state", parent.with_suffix("") / "subagents" / "workflows" / "wf_fixture")

    day = _run(tmp_path, support.parent_records(), before=indexed)
    assert day["classes"] == {rs.CLASS_AGREE: 1} and day["excluded"] == {} and day["skips"] == {}


def _result(rows: List[Any], total: int) -> Any:
    return SimpleNamespace(state="ok", subagents=rows, counts=SimpleNamespace(total=total, listed=len(rows)))


def _row(agent: str, status: str, reason: str, end: Any = None) -> Any:
    return SimpleNamespace(id=agent, status=status, status_reason=reason, end_status=end, last_activity_at=None, started_at=None)


def _thread(task: str, status: str, agent: str, start: int) -> Dict[str, Any]:
    return {"kind": "agent", "task_id": task, "tool_use_id": task, "status": status, "end_off": None if status == "running" else start + 5,
            "start_off": start, "agent_id": agent, "parked": False, "file_key": "main"}


def test_every_old_row_is_compared_or_excluded_with_a_reason(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    old = _result([_row("a1", "unknown", "transcript_unreadable"), _row("a2", "running", "no_end_recorded")], total=2)
    rows = {"threads": [_thread("t1", "running", "a1", 10), _thread("t2", "running", "a2", 20)]}
    sub.compare(shadows, CONV, old, rows, {})
    day = _day(shadows)
    assert day["excluded"] == {f"{sub.EXCLUDE_UNREADABLE}:transcript_unreadable": 1} and day["classes"] == {rs.CLASS_AGREE: 1}


def test_an_old_agent_past_the_index_row_cap_is_excluded_not_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(index_read, "MAX_THREADS", 1)
    shadows = support.shadows(tmp_path)
    old = _result([_row("a1", "running", "no_end_recorded"), _row("a2", "running", "no_end_recorded")], total=2)
    sub.compare(shadows, CONV, old, {"threads": [_thread("t2", "running", "a2", 20)]}, {})
    day = _day(shadows)
    assert day["excluded"] == {sub.EXCLUDE_CAP: 1} and day["classes"] == {rs.CLASS_AGREE: 1}


def test_the_alias_maps_are_built_once_per_comparison(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[int] = []
    real = joins.aliases_of
    monkeypatch.setattr(joins, "aliases_of", lambda agents: calls.append(1) or real(agents))
    old = _result([_row(f"a{n}", "running", "no_end_recorded") for n in range(6)], total=6)
    sub.compare(support.shadows(tmp_path), CONV, old, {"threads": [_thread(f"t{n}", "running", f"a{n}", n) for n in range(6)]}, {})
    assert calls == [1]


def test_the_parent_growing_after_the_snapshot_is_a_skip_never_a_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    support.append(parent, [support.user(30, support._notice(support.OPEN_ID, "c3"), origin={"kind": "task-notification"})])
    state = tmp_path / "state2"
    support.build_index(state, parent)
    support.index_agent_files(state, parent.with_suffix("") / "subagents")
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows)
    day = _day(shadows)
    assert day["skips"] == {sub.SKIP_MOVED: 1} and day["classes"] == {}


def test_an_agent_file_the_index_has_not_read_is_a_skip(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    shadows = support.shadows(tmp_path)
    with (parent.with_suffix("") / "subagents" / f"agent-{support.OPEN_ID}.jsonl").open("ab") as handle:
        handle.write(b'{"type":"user"}\n')
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows)
    assert _day(shadows)["skips"] == {sub.SKIP_BEHIND: 1}


def test_a_shadow_that_raises_changes_no_tally_and_logs_ids_at_warn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.subagents import tally as tally_module
    from src.core.subagents.tally import SubagentTallyCache
    from src.core.timeline.shadow_worker import WORKER

    support.build(tmp_path, support.parent_records())
    plain = SubagentTallyCache(projects_dir=tmp_path).tally("claude", CONV, str(tmp_path), None, support.NOW)

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("private words that must never be logged")

    for name in ("begin", "submit"):
        monkeypatch.setattr(sub, "begin", lambda *_a, **_k: sub.Snapshot(0, ()))
        monkeypatch.setattr(sub, name, boom)
        logs: List[Any] = []
        monkeypatch.setattr(tally_module, "logger", SimpleNamespace(warning=lambda event, **kw: logs.append((event, kw))))
        got = SubagentTallyCache(projects_dir=tmp_path).tally("claude", CONV, str(tmp_path), None, support.NOW)
        assert got == plain
        assert [e for e, _ in logs if e.startswith("timeline_subagents_shadow")], logs
        assert logs[0][1] == {"conversation": CONV, "error": "RuntimeError"} and "private" not in repr(logs)
        monkeypatch.undo()
    monkeypatch.setattr(sub, "begin", lambda *_a, **_k: sub.Snapshot(0, ()))
    monkeypatch.setattr(sub, "observe", boom)
    assert SubagentTallyCache(projects_dir=tmp_path).tally("claude", CONV, str(tmp_path), None, support.NOW) == plain
    assert WORKER.drain()
    thread = WORKER._thread
    assert thread is not None and thread.is_alive(), "the raising job did not end the worker thread"
    ran: List[int] = []
    WORKER.submit(lambda: ran.append(1))
    assert WORKER.drain() and ran == [1] and WORKER._thread is thread


def test_the_comparison_runs_off_the_readers_path_and_a_full_queue_is_a_counted_skip(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    worker, gate, started = ShadowWorker(capacity=1), threading.Event(), threading.Event()
    worker.submit(lambda: (started.set(), gate.wait(5)))
    assert started.wait(5)
    sub.submit(CONV, parent, result, snapshot, state_dir=state, shadows=shadows, worker=worker)
    sub.submit(CONV, parent, result, snapshot, state_dir=state, shadows=shadows, worker=worker)
    assert shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]["skips"] == {sub.SKIP_QUEUE: 1}
    gate.set()
    assert worker.drain() and _day(shadows)["classes"] == {rs.CLASS_AGREE: 1}
