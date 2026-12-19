
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from src.core.subagents import activity_rule
from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.test_agent_states_parked import row_of
from tests.python.timeline.test_resumed_agent_read_time import CALL, Rig, at, write_agent_file


def cut_rig(tmp_path: Path) -> Rig:
    real = tmp_path / "agent-aa11.jsonl"
    write_agent_file(real, ("assistant", 5, {}))
    (tmp_path / "agent-aa11.meta.json").write_text(json.dumps({"agentType": "general-purpose", "toolUseId": CALL}))
    rig = Rig(tmp_path / "db", real)
    rig.feed("main", 1, "human")
    rig.feed("main", 2, "call", "Agent", CALL, subagent_type="general-purpose")
    rig.feed("agent", 4, "human")
    rig.conn.execute("UPDATE files SET file_key = 'aa11' WHERE file_id = ?", (rig.agent_file,))
    rig.conn.commit()
    return rig


def test_a_cut_foreground_agent_reads_silent_after_thirty_minutes(tmp_path: Path) -> None:
    rig = cut_rig(tmp_path)
    row = row_of(rig, at(5) + activity_rule.SILENT_AFTER + timedelta(seconds=5), AgentFacts())
    assert row["status"] == "unknown" and row["status_reason"] == "silent" and row["tool_use_id"] == CALL


def test_a_cut_foreground_agent_before_the_process_start_reads_process_restarted(tmp_path: Path) -> None:
    row = row_of(cut_rig(tmp_path), at(60), AgentFacts(process_started_at=at(30)))
    assert row["status"] == "unknown" and row["status_reason"] == "process_restarted"


def test_a_young_cut_foreground_agent_still_reads_running(tmp_path: Path) -> None:
    assert row_of(cut_rig(tmp_path), at(60), AgentFacts())["status"] == "running"


def test_without_facts_the_row_is_unchanged(tmp_path: Path) -> None:
    row = row_of(cut_rig(tmp_path), at(5 + 3600), None)
    assert row["status"] == "running" and "status_reason" not in row


def test_a_call_with_no_file_stays_running(tmp_path: Path) -> None:
    rig = cut_rig(tmp_path)
    rig.conn.execute("DELETE FROM files WHERE file_id = ?", (rig.agent_file,))
    rig.conn.commit()
    row = row_of(rig, at(5 + 3600), AgentFacts())
    assert row["tool_use_id"] == CALL and row["status"] == "running" and "status_reason" not in row
