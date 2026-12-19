
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from src.core.subagents import files
from src.core.subagents.reader import read_subagents
from src.core.timeline import model, shadow_agent_proofs as proofs, shadow_subagents as sub
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_KNOWN, CLASS_REAL
from tests.helpers import subagent_fixture as fx
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV, append, build_index
from tests.python.timeline.fold_fixtures import agent_launch, assistant, at, call, user

RAN_ID, CALL_ID = "a5000000000000005", "toolu_ran"
REFUSED = "The user doesn't want to proceed with this tool use. The tool use was rejected."


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]


def _refused_result(second: int, call_id: str) -> Dict[str, Any]:
    return user(second, [{"type": "tool_result", "tool_use_id": call_id, "content": REFUSED, "is_error": True}], toolUseResult="User rejected tool use")


def _build(tmp_path: Path, records: List[Dict[str, Any]], agent_lines_at: str = "2026-11-01T10:00:02.000Z") -> Any:
    files.reset_caches_for_tests()
    parent = tmp_path / "proj" / f"{CONV}.jsonl"
    append(parent, records)
    folder = parent.with_suffix("") / "subagents"
    folder.mkdir(parents=True)
    (folder / f"agent-{RAN_ID}.meta.json").write_text(json.dumps({"agentType": "worker", "description": "fixture", "spawnDepth": 1, "toolUseId": CALL_ID}))
    fx._write_lines(folder / f"agent-{RAN_ID}.jsonl", [fx.user(RAN_ID, "2026-11-01T10:00:01.000Z"), fx.assistant(RAN_ID, agent_lines_at)])
    state = tmp_path / "state"
    build_index(state, parent)
    support.index_agent_files(state, folder)
    return state, parent


OLD_NOW = support.NOW + timedelta(hours=1)


def _shadow_once(tmp_path: Path, state: Path, parent: Path, old_now: Any = OLD_NOW) -> Any:
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=old_now)
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows)
    return shadows, result


def _refused_parent(extra: List[Dict[str, Any]] = ()) -> List[Dict[str, Any]]:
    return [user(0, "prompt", origin={"kind": "human"}, promptSource="typed"), assistant(1, [call(CALL_ID, "Agent")]), _refused_result(5, CALL_ID),
            assistant(6, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn"), *extra]


def test_a_refused_agent_that_ran_reads_silent_but_ended_is_a_declared_bug(tmp_path: Path) -> None:
    state, parent = _build(tmp_path, _refused_parent())
    shadows, result = _shadow_once(tmp_path, state, parent)
    assert [(r.status, r.status_reason) for r in result.subagents] == [("unknown", "silent")], "the fixture must give the old reader the live shape"
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {sub.BUG_REJECTED_END: 1}, day


def test_an_agent_that_wrote_after_the_refusal_stays_real(tmp_path: Path) -> None:
    state, parent = _build(tmp_path, _refused_parent(), agent_lines_at="2026-11-01T10:20:00.000Z")
    day = _day(_shadow_once(tmp_path, state, parent)[0])
    assert sub.BUG_REJECTED_END not in day["known"], day


def _row(**over: Any) -> Dict[str, Any]:
    base = {"end": "ended:cancelled", "agent_id": None, "ended_at": "2026-11-01T10:00:05.000Z", "started_at": "2026-11-01T10:00:01.000Z"}
    return {**base, **over}


@pytest.mark.parametrize("case", ["not_silent", "has_agent_id", "completed_end", "agent_wrote_later", "no_end_time", "still_open"])
def test_rejected_end_needs_every_part_of_its_proof(case: str) -> None:
    row, silent, last = _row(), True, "2026-11-01T10:00:02.000Z"
    if case == "not_silent":
        silent = False
    elif case == "has_agent_id":
        row = _row(agent_id="a1")
    elif case == "completed_end":
        row = _row(end="ended:completed")
    elif case == "agent_wrote_later":
        last = "2026-11-01T10:09:00.000Z"
    elif case == "no_end_time":
        row = _row(ended_at=None)
    else:
        row = _row(end=proofs.OPEN)
    assert proofs.rejected_unread(row, silent, last) is False
    assert proofs.rejected_unread(_row(), True, "2026-11-01T10:00:02.000Z") is True


def _pending_parent() -> List[Dict[str, Any]]:
    return _refused_parent([assistant(10, [call("toolu_waiting", "Agent")])])


def test_a_launch_waiting_for_its_result_is_excluded_not_compared(tmp_path: Path) -> None:
    state, parent = _build(tmp_path, _pending_parent())
    shadows, _ = _shadow_once(tmp_path, state, parent)
    day = _day(shadows)
    assert day["excluded"] == {proofs.EXCLUDE_PENDING: 1}, day
    assert CLASS_REAL not in day["classes"], day


def test_a_launch_waiting_for_hours_is_still_pending(tmp_path: Path) -> None:
    state, parent = _build(tmp_path, _pending_parent())
    started = model.parse_time(at(10))
    shadows, _ = _shadow_once(tmp_path, state, parent, started + timedelta(hours=5))
    day = _day(shadows)
    assert day["excluded"] == {proofs.EXCLUDE_PENDING: 1}, day
    assert CLASS_REAL not in day["classes"], day


def test_a_call_the_conversation_moved_past_is_not_pending(tmp_path: Path) -> None:
    state, parent = _build(tmp_path, _pending_parent() + [user(11, "next prompt", origin={"kind": "human"}, promptSource="typed")])
    shadows, _ = _shadow_once(tmp_path, state, parent)
    assert proofs.EXCLUDE_PENDING not in _day(shadows)["excluded"], _day(shadows)


@pytest.mark.parametrize("case", ["has_agent_id", "ended"])
def test_pending_launch_needs_every_part_of_its_proof(case: str) -> None:
    row = {"end": proofs.OPEN, "agent_id": None, "started_at": "2026-11-01T10:00:00.000Z"}
    assert proofs.pending_launch(row) is True
    assert proofs.pending_launch({**row, "started_at": None}) is True
    assert proofs.pending_launch({"has_agent_id": {**row, "agent_id": "a1"}, "ended": {**row, "end": "ended:completed"}}[case]) is False


def _taskstop_parent(success: bool = True, task_id: str = RAN_ID) -> List[Dict[str, Any]]:
    message = f"Successfully stopped task: {task_id} (fixture)" if success else f"Task {task_id} is not running"
    stop = user(7, [{"type": "tool_result", "tool_use_id": "toolu_stop", "content": "ok"}],
                toolUseResult={"message": message, "task_id": task_id, "task_type": "local_agent"})
    return [user(0, "prompt", origin={"kind": "human"}, promptSource="typed"), assistant(1, [call(CALL_ID, "Agent")]), agent_launch(2, CALL_ID, RAN_ID),
            assistant(6, [call("toolu_stop", "TaskStop")]), stop, assistant(9, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]


def test_an_agent_stopped_by_taskstop_agrees_with_the_old_reader(tmp_path: Path) -> None:
    state, parent = _build(tmp_path, _taskstop_parent())
    shadows, result = _shadow_once(tmp_path, state, parent)
    assert [(r.status, r.end_status) for r in result.subagents] == [("done", "stopped")], "the fixture must give the old reader a TaskStop end"
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["gaps"] == {} and day["real_fields"] == {}, day


def test_a_stopped_agent_the_parent_never_task_stopped_is_real(tmp_path: Path) -> None:
    row = SimpleNamespace(id=RAN_ID, status="done", status_reason="end_recorded", end_status="stopped", last_activity_at="2026-11-01T10:00:02Z", started_at="2026-11-01T10:00:01Z")
    result = SimpleNamespace(subagents=[row], counts=SimpleNamespace(total=1, listed=1))
    thread = {"kind": "agent", "task_id": CALL_ID, "tool_use_id": CALL_ID, "agent_id": RAN_ID, "start_off": 5, "end_off": None, "status": "running",
              "file_key": "main", "end_file_key": None, "parked": False, "inherited": False, "ended_at": None, "started_at": "2026-11-01T10:00:01Z"}
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, {"threads": [thread], "todo": None}, {RAN_ID: CALL_ID})
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day["gaps"] == {} and day["real_fields"] == {"end": 1}, day
