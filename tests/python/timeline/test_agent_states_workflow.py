
from __future__ import annotations

import json
import os
from pathlib import Path

from src.core.subagents import files, workflow_ends
from src.core.timeline import index_read
from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.t14x_support import CONV
from tests.python.timeline.test_resumed_agent_read_time import AGENT, Rig, at, write_agent_file

HOUR = 3600


def workflow_rig(tmp_path: Path, journal_lines: list, journal_at: float) -> Rig:
    folder = tmp_path / "subagents" / "workflows" / "wf_x"
    folder.mkdir(parents=True)
    write_agent_file(folder / f"agent-{AGENT}.jsonl", ("assistant", 5, {}))
    journal = folder / "journal.jsonl"
    journal.write_text("\n".join(json.dumps(line) for line in journal_lines) + "\n")
    stamp = at(journal_at).timestamp()
    os.utime(journal, (stamp, stamp))
    files.reset_caches_for_tests()
    workflow_ends.reset_journal_cache_for_tests()
    rig = Rig(tmp_path / "db", folder / f"agent-{AGENT}.jsonl")
    rig.feed("main", 1, "human")
    rig.feed("agent", 4, "human")
    rig.feed("agent", 5, "reply")
    return rig


def agent_row(rig: Rig, seconds: float, facts: AgentFacts | None) -> dict:
    rows = [t for t in index_read.thread_rows(rig.dir, CONV, now=at(seconds), facts=facts)["threads"] if t["kind"] == "agent"]
    assert len(rows) == 1
    return rows[0]


def test_a_workflow_agent_with_a_journal_result_is_ended_whatever_its_age(tmp_path: Path) -> None:
    rig = workflow_rig(tmp_path, [{"type": "result", "agentId": AGENT, "result": {"x": 1}}], journal_at=6)
    row = agent_row(rig, 5 + HOUR, AgentFacts())
    assert row["status"] == "completed" and row["ended_at"] is not None and "status_reason" not in row


def test_a_result_of_null_is_a_failed_end(tmp_path: Path) -> None:
    rig = workflow_rig(tmp_path, [{"type": "result", "agentId": AGENT, "result": None}], journal_at=6)
    assert agent_row(rig, 5 + HOUR, AgentFacts())["status"] == "failed"


def test_a_just_finished_workflow_agent_does_not_read_running(tmp_path: Path) -> None:
    rig = workflow_rig(tmp_path, [{"type": "result", "agentId": AGENT, "result": {}}], journal_at=6)
    assert agent_row(rig, 36, AgentFacts())["status"] == "completed"


def test_a_workflow_agent_with_no_journal_result_goes_quiet_like_any_agent(tmp_path: Path) -> None:
    rig = workflow_rig(tmp_path, [{"type": "result", "agentId": "bb22", "result": {}}], journal_at=6)
    assert agent_row(rig, 36, AgentFacts())["status"] == "running"
    assert agent_row(rig, 5 + HOUR, AgentFacts())["status_reason"] == "silent"


def test_activity_after_the_journal_end_reopens_it(tmp_path: Path) -> None:
    rig = workflow_rig(tmp_path, [{"type": "result", "agentId": AGENT, "result": {}}], journal_at=6)
    write_agent_file(Path(rig.conn.execute("SELECT real_path FROM files WHERE file_id = ?", (rig.agent_file,)).fetchone()[0]), ("assistant", 5, {}), ("assistant", 100, {}))
    files.reset_caches_for_tests()
    rig.feed("agent", 100, "human", "again")
    assert agent_row(rig, 110, AgentFacts())["status_reason"] == "resumed_after_end"
