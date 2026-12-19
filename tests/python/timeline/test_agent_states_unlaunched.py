
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from src.core.timeline import index_read
from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.t14x_support import CONV, notice
from tests.python.timeline.test_agent_states_parked import PARKED_NOTE
from tests.python.timeline.test_resumed_agent_read_time import AGENT, CALL, Rig, at, write_agent_file


def agents(rig: Rig, now: datetime, facts: AgentFacts | None) -> List[Dict[str, Any]]:
    return [t for t in index_read.thread_rows(rig.dir, CONV, now=now, facts=facts)["threads"] if t["kind"] == "agent"]


def test_an_agent_file_with_no_launch_gets_a_row_only_with_facts(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.feed("main", 1, "human")
    rig.feed("agent", 4, "human")
    assert agents(rig, at(10), None) == []
    row = agents(rig, at(10), AgentFacts())[0]
    assert row["task_id"] == AGENT and row["agent_id"] == AGENT and row["status"] == "running" and row["status_reason"] == "no_end_recorded"
    assert row["file_key"] == AGENT and row["started_at"] is not None
    assert agents(rig, at(4 + 3600), AgentFacts())[0]["status"] == "unknown"


def test_an_agent_woken_by_a_send_message_reads_the_end_notices_that_name_it(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.feed("main", 1, "human")
    rig.feed("agent", 4, "human")
    rig.feed("agent", 50, "reply")
    rig.feed("main", 60, "call", "SendMessage", "toolu_send", to=AGENT, message="m")
    rig.feed("main", 61, "queue", "enqueue", notice(AGENT, tool_use="toolu_send"))
    row = agents(rig, at(100), AgentFacts())[0]
    assert row["status"] == "completed" and row["ended_at"] is not None and row["end_file_key"] == "main"


def test_a_parked_notice_for_an_unlaunched_agent_goes_through_the_parked_check(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.feed("main", 1, "human")
    rig.feed("agent", 4, "human")
    rig.feed("main", 61, "queue", "enqueue", notice(AGENT, extra=PARKED_NOTE))
    assert agents(rig, at(100), AgentFacts(parked_alive=lambda a: True))[0]["status"] == "parked"
    assert agents(rig, at(100), AgentFacts())[0]["status_reason"] == "parked_unmeasured"


def test_an_agent_whose_meta_names_a_launched_call_is_not_a_second_row(tmp_path: Path) -> None:
    real = tmp_path / "agent-aa11.jsonl"
    write_agent_file(real, ("assistant", 5, {}))
    (tmp_path / "agent-aa11.meta.json").write_text(json.dumps({"agentType": "general-purpose", "toolUseId": CALL}))
    rig = Rig(tmp_path / "db", real)
    rig.feed("main", 1, "human")
    rig.feed("main", 2, "call", "Agent", CALL, subagent_type="general-purpose")
    rig.conn.execute("UPDATE files SET file_key = 'aa11' WHERE file_id = ?", (rig.agent_file,))
    rig.conn.commit()
    rows = agents(rig, at(10), AgentFacts())
    assert [r["tool_use_id"] for r in rows] == [CALL]
