
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

from src.core.timeline import agent_facts, index_read
from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.t14x_support import CONV, notice
from tests.python.timeline.test_resumed_agent_read_time import AGENT, Rig, at

PARKED_NOTE = "<note>This agent stopped with background work of its own still running.</note>"


def parked_rig(tmp_path: Path) -> Rig:
    rig = Rig(tmp_path)
    rig.feed("main", 1, "human")
    rig.feed("main", 2, "call", "Agent", "toolu_launch", subagent_type="general-purpose")
    rig.feed("main", 3, "result", "toolu_launch", f"Async agent launched successfully. agentId: {AGENT}", {"isAsync": True, "status": "async_launched", "agentId": AGENT})
    rig.feed("agent", 4, "human")
    rig.feed("agent", 99, "reply")
    rig.feed("main", 100, "queue", "enqueue", notice(AGENT, tool_use="toolu_launch", extra=PARKED_NOTE))
    return rig


def row_of(rig: Rig, now: datetime, facts: Optional[AgentFacts]) -> Dict[str, Any]:
    found = index_read.thread_rows(rig.dir, CONV, now=now, facts=facts)
    rows = [t for t in found["threads"] if t["kind"] == "agent"]
    assert len(rows) == 1
    return rows[0]


def test_without_facts_a_parked_row_keeps_the_answer_consumers_read_today(tmp_path: Path) -> None:
    row = row_of(parked_rig(tmp_path), at(200), None)
    assert row["status"] == "running" and row["parked"] is True and "status_reason" not in row


def test_parked_work_measured_alive_reads_parked_and_never_running(tmp_path: Path) -> None:
    rig = parked_rig(tmp_path)
    facts = AgentFacts(parked_alive=lambda agent: agent == AGENT or None)
    for now in (at(200), at(200) + timedelta(days=1)):
        row = row_of(rig, now, facts)
        assert row["status"] == "parked" and row["status_reason"] == "background_work_alive"


def test_parked_work_not_measured_reads_unknown(tmp_path: Path) -> None:
    rig = parked_rig(tmp_path)
    for facts in (AgentFacts(parked_alive=lambda agent: None), AgentFacts()):
        row = row_of(rig, at(200), facts)
        assert row["status"] == "unknown" and row["status_reason"] == "parked_unmeasured"


def test_parked_work_measured_gone_reads_the_notices_end(tmp_path: Path) -> None:
    row = row_of(parked_rig(tmp_path), at(200), AgentFacts(parked_alive=lambda agent: False))
    assert row["status"] == "completed" and row["status_reason"] == "parked_work_gone"
    assert row["ended_at"] is not None and row["parked"] is False


def test_the_verdict_function_is_built_from_a_parked_work_answer_without_importing_it() -> None:
    entry = lambda agent, live: SimpleNamespace(agent_id=agent, live=live)  # noqa: E731
    work = SimpleNamespace(state="live", live=1, unmeasured=1, entries=(entry("a1", True), entry("a2", False)))
    verdict = agent_facts.parked_verdicts(work)
    assert (verdict("a1"), verdict("a2"), verdict("a3")) == (True, None, False)
    capped = SimpleNamespace(state="live", live=30, unmeasured=0, entries=(entry("a1", True),))
    assert agent_facts.parked_verdicts(capped)("a9") is None
    assert agent_facts.parked_verdicts(SimpleNamespace(state="none", live=0, unmeasured=0, entries=()))("a1") is False
    assert agent_facts.parked_verdicts(None) is None


def test_an_agent_woken_after_its_parked_notice_is_not_parked(tmp_path: Path) -> None:
    rig = parked_rig(tmp_path)
    rig.feed("agent", 160, "human", "keep going")
    rig.feed("agent", 170, "reply")
    row = row_of(rig, at(200), AgentFacts(parked_alive=lambda agent: True))
    assert row["status"] == "running" and row["status_reason"] == "no_end_recorded" and row["parked"] is False
