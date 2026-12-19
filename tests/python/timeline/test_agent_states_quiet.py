
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from src.core.subagents import activity_rule, files
from src.core.timeline import index_read
from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.t14x_support import CONV
from tests.python.timeline.test_agent_states_parked import row_of
from tests.python.timeline.test_resumed_agent_read_time import AGENT, CALL, Rig, at, write_agent_file


def working_rig(tmp_path: Path, real: Optional[Path] = None) -> Rig:
    rig = Rig(tmp_path, real)
    rig.feed("main", 1, "human")
    rig.feed("main", 2, "call", "Agent", CALL, subagent_type="general-purpose")
    rig.feed("main", 3, "result", CALL, f"Async agent launched successfully. agentId: {AGENT}", {"isAsync": True, "status": "async_launched", "agentId": AGENT})
    rig.feed("agent", 4, "human")
    return rig


def test_without_facts_an_agent_with_no_end_reads_running_whatever_its_age(tmp_path: Path) -> None:
    rig = working_rig(tmp_path)
    assert row_of(rig, at(4) + timedelta(days=100), None)["status"] == "running"


def test_an_agent_with_no_end_and_no_line_for_thirty_minutes_reads_unknown_silent(tmp_path: Path) -> None:
    rig = working_rig(tmp_path)
    facts = AgentFacts()
    fresh = row_of(rig, at(4) + activity_rule.SILENT_AFTER - timedelta(seconds=1), facts)
    assert fresh["status"] == "running" and fresh["status_reason"] == "no_end_recorded"
    stale = row_of(rig, at(4) + activity_rule.SILENT_AFTER + timedelta(seconds=1), facts)
    assert stale["status"] == "unknown" and stale["status_reason"] == "silent"


def test_the_last_real_line_of_the_file_decides_not_when_the_turn_opened(tmp_path: Path) -> None:
    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 3000, {}), ("attachment", 9000, {}))
    rig = working_rig(tmp_path / "db", real)
    assert row_of(rig, at(3100), AgentFacts())["status"] == "running"
    assert row_of(rig, at(3000) + activity_rule.SILENT_AFTER + timedelta(seconds=5), AgentFacts())["status"] == "unknown"


def test_an_agent_whose_last_line_predates_the_process_start_reads_process_restarted(tmp_path: Path) -> None:
    rig = working_rig(tmp_path)
    facts = AgentFacts(process_started_at=at(60))
    row = row_of(rig, at(70), facts)
    assert row["status"] == "unknown" and row["status_reason"] == "process_restarted"
    assert row_of(rig, at(70), AgentFacts(process_started_at=at(3)))["status"] == "running"
    assert row_of(rig, at(70), AgentFacts())["status"] == "running"


def test_a_resumed_agent_also_reads_process_restarted(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    assert row_of(rig, at(170), AgentFacts())["status_reason"] == "resumed_after_end"
    row = row_of(rig, at(170), AgentFacts(process_started_at=at(165)))
    assert row["status"] == "unknown" and row["status_reason"] == "process_restarted"


def test_a_fresh_agent_reads_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reads = []
    real_read = files._read_line_facts_uncached
    monkeypatch.setattr(files, "_read_line_facts_uncached", lambda *a, **k: (reads.append(1), real_read(*a, **k))[1])
    files.reset_caches_for_tests()
    rig = working_rig(tmp_path)
    assert row_of(rig, at(100), AgentFacts(process_started_at=at(3)))["status"] == "running" and reads == []
