
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from src.core.subagents import activity_rule, files
from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.test_agent_states_parked import row_of
from tests.python.timeline.test_agent_states_quiet import working_rig
from tests.python.timeline.test_resumed_agent_read_time import at, write_agent_file

LATE = 2000


def closed_early_rig(tmp_path: Path):
    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 5, {}), ("assistant", LATE, {}))
    files.reset_caches_for_tests()
    rig = working_rig(tmp_path / "db", real)
    rig.feed("agent", 5, "reply")
    return rig


def test_a_closed_turn_that_looks_silent_is_judged_by_the_file_tail(tmp_path: Path) -> None:
    rig = closed_early_rig(tmp_path)
    row = row_of(rig, at(LATE + 60), AgentFacts())
    assert row["status"] == "running" and row["status_reason"] == "no_end_recorded"


def test_a_closed_turn_whose_file_really_is_quiet_still_reads_silent(tmp_path: Path) -> None:
    rig = closed_early_rig(tmp_path)
    row = row_of(rig, at(LATE) + activity_rule.SILENT_AFTER + timedelta(seconds=5), AgentFacts())
    assert row["status"] == "unknown" and row["status_reason"] == "silent"


def test_a_closed_turn_before_the_process_start_is_judged_by_the_tail_too(tmp_path: Path) -> None:
    rig = closed_early_rig(tmp_path)
    row = row_of(rig, at(LATE + 60), AgentFacts(process_started_at=at(100)))
    assert row["status"] == "running"


def resumed_closed_early_rig(tmp_path: Path):
    from tests.python.timeline.test_resumed_agent_read_time import Rig

    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 99, {}), ("assistant", 170, {}), ("assistant", LATE, {}))
    files.reset_caches_for_tests()
    rig = Rig(tmp_path / "db", real)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    rig.feed("agent", 170, "reply")
    return rig


def test_a_resumed_agent_whose_turn_closed_early_still_reads_running_with_and_without_facts(tmp_path: Path) -> None:
    rig = resumed_closed_early_rig(tmp_path)
    for facts in (None, AgentFacts()):
        row = row_of(rig, at(LATE + 60), facts)
        assert row["status"] == "running" and row["status_reason"] == "resumed_after_end", facts


def test_a_resumed_agent_really_quiet_still_reads_silent(tmp_path: Path) -> None:
    row = row_of(resumed_closed_early_rig(tmp_path), at(LATE) + activity_rule.SILENT_AFTER + timedelta(seconds=5), None)
    assert row["status"] == "unknown" and row["status_reason"] == "silent"


def test_a_parked_notice_older_than_work_the_closed_turn_hides_does_not_stand(tmp_path: Path) -> None:
    from tests.python.timeline.t14x_support import notice
    from tests.python.timeline.test_agent_states_parked import PARKED_NOTE
    from tests.python.timeline.test_resumed_agent_read_time import AGENT, CALL, Rig

    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 99, {}), ("assistant", LATE, {}))
    files.reset_caches_for_tests()
    rig = Rig(tmp_path / "db", real)
    rig.feed("main", 1, "human")
    rig.feed("main", 2, "call", "Agent", CALL, subagent_type="general-purpose")
    rig.feed("main", 3, "result", CALL, f"Async agent launched successfully. agentId: {AGENT}", {"isAsync": True, "status": "async_launched", "agentId": AGENT})
    rig.feed("agent", 4, "human")
    rig.feed("agent", 99, "reply")
    rig.feed("main", 100, "queue", "enqueue", notice(AGENT, tool_use=CALL, extra=PARKED_NOTE))
    row = row_of(rig, at(LATE + 60), AgentFacts(parked_alive=lambda a: True))
    assert row["status"] == "running" and row["status_reason"] == "no_end_recorded"
