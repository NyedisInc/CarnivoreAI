
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

import structlog

from src.core.subagents import activity_rule
from src.core.timeline import index_states, model
from src.core.timeline.agent_facts import AgentFacts
from src.core.timeline.model import THREAD_AGENT

logger = structlog.get_logger(__name__)

REASON_RESUMED: str = "resumed_after_end"
def _newest_agent_rows(threads: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    seen: Dict[str, Dict[str, Any]] = {}
    for row in threads:
        agent = row.get("agent_id")
        if row["kind"] == THREAD_AGENT and agent and agent not in seen:
            seen[agent] = row
    return {a: r for a, r in seen.items() if r["status"] != model.STATUS_RUNNING and model.parse_time(r["ended_at"]) is not None}


def _parked_after(conn: Any, conv_id: int, agent: str, since: datetime) -> bool:
    rows = conn.execute("SELECT t FROM agent_ends INDEXED BY ix_agent_ends_key WHERE conv_id = ? AND agent_key = ? AND parked = 1", (conv_id, agent))
    return any((at := model.parse_time(t)) is not None and at >= since for (t,) in rows)


def _reopen(row: Dict[str, Any], status: str, reason: str, parked: bool = False) -> None:
    row["earlier_end"] = {k: row[k] for k in ("status", "ended_at", "end_off", "end_file_key")}
    row.update(status=status, status_reason=reason, end_off=None, end_file_key=None, ended_at=None, parked=parked or row["parked"])


def reopen_resumed(conn: Any, conv_id: int, threads: List[Dict[str, Any]], now: datetime, facts: Optional[AgentFacts] = None) -> None:
    ended = _newest_agent_rows(threads)
    if ended:
        _reopen_ended(conn, conv_id, ended, now, facts)
    if facts is not None:
        index_states.judge_open(conn, conv_id, threads, now, facts)


def _reopen_ended(conn: Any, conv_id: int, ended: Dict[str, Dict[str, Any]], now: datetime, facts: Optional[AgentFacts]) -> None:
    for agent, (bound, closed, path) in index_states.latest_signs(conn, conv_id, list(ended)).items():
        row = ended[agent]
        end_at, seen = model.parse_time(row["ended_at"]), index_states.activity_of(bound, closed, path)
        if seen is None or end_at is None or activity_rule.end_covers_activity(end_at, seen):
            continue
        if _parked_after(conn, conv_id, agent, seen - activity_rule.CLOCK_SKEW):
            _reopen(row, model.STATUS_RUNNING, REASON_RESUMED, parked=True)
        elif quiet := index_states.judged_quiet((bound, closed, path), now, facts.process_started_at if facts is not None else None)[1]:
            _reopen(row, *quiet)
        else:
            _reopen(row, model.STATUS_RUNNING, REASON_RESUMED)
