
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional

import pytest

from src.core.pipeline import plugin_db
from src.core.subagents.reader import read_subagents
from src.core.timeline import plugin
from tests.helpers import subagent_fixture as fx
from tests.python.timeline import order_matrix as om
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV, append, build_index
from tests.python.timeline.fold_fixtures import assistant, at, call, result, user
from tests.python.timeline.order_matrix import MAIN, end, human, launch, send, sync
from tests.python.timeline.test_t14f_order_matrix_r5 import Case, _options

A, X = "a5555555555555555", "a1111111111111111"
F, G = "aspawner0000000001", "aspawner0000000003"

CASES: Dict[str, Case] = {
    "n1_end_same_ms_as_resume_launch": Case(human() + launch(MAIN, "toolu_L", A) + human(F) + launch(F, "toolu_r2", A) + end(A, "killed"),
                                            [("toolu_L", "killed"), ("toolu_r2", "running")], [0, 1000, 1500, 9000, 10000, 10000, 10000]),
    "n2_only_runs_within_skew_after": Case(human() + human(F) + human(G) + end(A, "failed") + launch(F, "toolu_f", A) + launch(G, "toolu_g", A),
                                           [("toolu_f", "failed"), ("toolu_g", "running")], [0, 100, 200, 10000, 10500, 10500, 11000, 11000]),
    "n3_agent_file_send_then_task_resume": Case(
        human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + human(F) + send(F, "toolu_S", A) + end(A, "killed", "toolu_S")
        + human(G) + launch(G, "toolu_r2", A) + end(A, "failed", "toolu_r2"), [("toolu_L", "killed"), ("toolu_r2", "failed")]),
    "n4_head_holds_send_and_its_end": Case(
        human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + send(MAIN, "toolu_S", A) + end(A, "killed", "toolu_S")
        + human() + human(F) + launch(F, "toolu_r2", A) + end(A, "failed"), [("toolu_L", "killed"), ("toolu_r2", "failed")], None, frozenset(range(8))),
    "n5_two_resume_ends_same_ms": Case(
        human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + send(MAIN, "toolu_S1", A) + send(MAIN, "toolu_S2", A)
        + end(A, "killed", "toolu_S1") + end(A, "failed", "toolu_S2"), [("toolu_L", "failed")], [0, 1000, 1500, 3000, 4000, 4500, 5000, 5500, 9000, 9000]),
    "n6_late_launch_notice_after_resume_end": Case(
        human() + human(F) + sync(F, "toolu_1", "out", {"agentId": X, "status": "completed"}) + send(MAIN, "toolu_s1", X)
        + end(X, "failed", "toolu_s1") + end(X, "completed", "toolu_1"), [("toolu_1", "completed")]),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_rows_are_the_same_in_every_order_per_line_and_batched(name: str) -> None:
    case = CASES[name]
    if case.clock:
        assert om.differing(case.steps, **_options(case)) == {}
        return
    for ms in om.SPACINGS.values():
        assert om.differing(case.steps, clock=om.spaced(case.steps, ms), inherited=case.inherited) == {}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_rows_read_what_the_transcript_says(name: str) -> None:
    case = CASES[name]
    for batched in (False, True):
        rig = om.deliver_all(case.steps, range(len(case.steps)), batched=batched, **_options(case))
        assert rig.agents() == sorted(case.expect or [])


def test_the_batched_mode_resolves_once_per_run_of_one_file(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.timeline import index_agent_ends

    steps = CASES["n6_late_launch_notice_after_resume_end"].steps
    calls: List[int] = []
    real = index_agent_ends.resolve
    monkeypatch.setattr(index_agent_ends, "resolve", lambda conn, conv_id, keys: (calls.append(len(keys)), real(conn, conv_id, keys))[1])
    om.deliver_all(steps, range(len(steps)), batched=True)
    runs = sum(1 for i, s in enumerate(steps) if i == 0 or steps[i - 1].file != s.file)
    assert len(calls) == runs


def _notice(task: str, call_id: str, status: str, when: int) -> dict:
    record = user(0, f"<task-notification><task-id>{task}</task-id><tool-use-id>{call_id}</tool-use-id><status>{status}</status></task-notification>",
                  origin={"kind": "task-notification"})
    record["timestamp"] = at(when)
    return record


def _sidechain(agent: str, record: dict) -> dict:
    return {**record, "isSidechain": True, "agentId": agent, "sessionId": CONV}


def _old_reader_and_index(tmp: Path, resume_status: str, late_status: str) -> tuple:
    parent = tmp / "proj" / f"{CONV}.jsonl"
    append(parent, [
        user(0, "prompt", origin={"kind": "human"}, promptSource="typed"),
        assistant(1, [call("cF", "Agent")]),
        result(2, "cF", isAsync=True, agentId=F, status="async_launched"),
        assistant(30, [{"type": "tool_use", "id": "toolu_s1", "name": "SendMessage", "input": {"to": X, "message": "go on"}}]),
        result(31, "toolu_s1", success=True),
        _notice(X, "toolu_s1", resume_status, 40),
        _notice(X, "toolu_1", late_status, 50),
    ])
    folder = parent.with_suffix("") / "subagents"
    folder.mkdir(parents=True)
    (folder / f"agent-{F}.meta.json").write_text(json.dumps({"agentType": "worker", "description": "fixture", "spawnDepth": 1, "toolUseId": "cF"}))
    fx._write_lines(folder / f"agent-{F}.jsonl", [
        _sidechain(F, user(3, "task")), _sidechain(F, assistant(4, [call("toolu_1", "Agent")])),
        _sidechain(F, result(20, "toolu_1", agentId=X, status="completed", agentType="general-purpose"))])
    (folder / f"agent-{X}.meta.json").write_text(json.dumps({"agentType": "worker", "description": "fixture", "spawnDepth": 2,
                                                              "toolUseId": "toolu_1", "parentAgentId": F}))
    fx._write_lines(folder / f"agent-{X}.jsonl", [fx.user(X, at(5)), fx.assistant(X, at(35))])
    old = [a.end_status for a in read_subagents(parent, conversation_uuid=CONV, now=support.NOW).subagents if a.id == X]
    state = tmp / "state"
    build_index(state, parent)
    support.index_agent_files(state, folder)
    with closing(sqlite3.connect(plugin_db.db_path(state, plugin.TIMELINE))) as conn:
        new = [r[0] for r in conn.execute("SELECT status FROM threads WHERE thread_kind = 'agent' AND agent_id = ?", (X,))]
    return old, new


@pytest.mark.parametrize("resume_status", ["failed", "killed"])
def test_a_launch_notice_after_a_resume_end_reads_as_the_old_reader_reads_it(tmp_path: Path, resume_status: str) -> None:
    old, new = _old_reader_and_index(tmp_path, resume_status, "completed")
    assert old == ["completed"]
    assert new == old
