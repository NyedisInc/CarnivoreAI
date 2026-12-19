
from __future__ import annotations

from pathlib import Path

from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.test_agent_states_parked import row_of
from tests.python.timeline.test_agent_states_quiet import working_rig
from tests.python.timeline.test_resumed_agent_read_time import AGENT, Rig, at, write_agent_file


def resumed_by_task(rig: Rig) -> None:
    rig.launched_and_ended()
    rig.feed("main", 120, "call", "Agent", "toolu_r2", subagent_type="general-purpose")
    rig.feed("main", 121, "result", "toolu_r2", f"Async agent launched successfully. agentId: {AGENT}", {"isAsync": True, "status": "async_launched", "agentId": AGENT})


def newest(rig: Rig, facts: AgentFacts | None) -> dict:
    from src.core.timeline import index_read
    from tests.python.timeline.t14x_support import CONV

    found = index_read.thread_rows(rig.dir, CONV, now=at(200), facts=facts)
    return next(t for t in found["threads"] if t["tool_use_id"] == "toolu_r2")


def test_a_resume_whose_file_is_gone_keeps_the_recorded_end(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    resumed_by_task(rig)
    row = newest(rig, AgentFacts())
    assert row["status"] == "completed" and row["status_reason"] == "file_missing_end_kept" and row["ended_at"] is not None
    assert newest(rig, None)["status"] == "running"


def test_a_resume_whose_file_exists_is_judged_by_its_last_line(tmp_path: Path) -> None:
    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 170, {}))
    rig = Rig(tmp_path / "db", real)
    resumed_by_task(rig)
    assert newest(rig, AgentFacts())["status"] == "running"


def test_a_missing_file_with_no_earlier_end_changes_nothing(tmp_path: Path) -> None:
    rig = working_rig(tmp_path)
    assert row_of(rig, at(10), AgentFacts())["status"] == "running"
