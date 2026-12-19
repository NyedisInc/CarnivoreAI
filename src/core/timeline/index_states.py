
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from pathlib import Path

from src.core.subagents import activity_rule, files
from src.core.subagents.contract import SHAPE_OK
from src.core.timeline import index_unlaunched, model
from src.core.timeline.agent_facts import AgentFacts
from src.core.timeline.model import THREAD_AGENT

STATUS_PARKED, STATUS_UNKNOWN = "parked", "unknown"
REASON_PARKED_ALIVE, REASON_PARKED_GONE, REASON_PARKED_UNMEASURED = "background_work_alive", "parked_work_gone", "parked_unmeasured"
REASON_NO_END, REASON_RESTARTED, REASON_SILENT, REASON_FILE_MISSING = "no_end_recorded", "process_restarted", "silent", "file_missing_end_kept"
REASON_NO_FILE = "agent_file_missing"
_NEWEST_TURN = ("SELECT f.file_key, f.real_path, u.opened_at, u.ended_at FROM files f "
                "JOIN turns u ON u.file_id = f.file_id AND u.turn = (SELECT MAX(turn) FROM turns WHERE file_id = f.file_id) "
                "WHERE f.conv_id = ? AND f.file_kind = 'subagent' AND f.file_key IN ({marks})")
_PARKED_END = "SELECT t, status FROM agent_ends INDEXED BY ix_agent_ends_key WHERE conv_id = ? AND agent_key = ? AND parked = 1 ORDER BY t DESC LIMIT 1"


def latest_signs(conn: Any, conv_id: int, agents: List[str]) -> Dict[str, Tuple[Optional[datetime], bool, str]]:
    out: Dict[str, Tuple[Optional[datetime], bool, str]] = {}
    for key, path, opened, closed in conn.execute(_NEWEST_TURN.format(marks=",".join("?" * len(agents))), (conv_id, *agents)):
        times = [t for t in (model.parse_time(opened), model.parse_time(closed)) if t is not None]
        bound = max(times) if times else None
        if key not in out or (bound is not None and (out[key][0] is None or bound > out[key][0])):
            out[key] = (bound, closed is not None, path)
    return out


def _tail_activity(path: str) -> Optional[datetime]:
    facts = files.read_line_facts(Path(path))
    return (facts.last_at or facts.mtime) if facts.state == SHAPE_OK else None


def activity_of(bound: Optional[datetime], closed: bool, path: str) -> Optional[datetime]:
    if closed:
        return bound
    return _tail_activity(path) or bound


def quiet_state(seen: datetime, now: datetime, process_started_at: Optional[datetime]) -> Optional[Tuple[str, str]]:
    if process_started_at is not None and seen < process_started_at:
        return STATUS_UNKNOWN, REASON_RESTARTED
    if activity_rule.is_silent(seen, now):
        return STATUS_UNKNOWN, REASON_SILENT
    return None


def _newest_rows(threads: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    seen: Dict[str, Dict[str, Any]] = {}
    for row in threads:
        agent = row.get("agent_id")
        if row["kind"] == THREAD_AGENT and agent and agent not in seen:
            seen[agent] = row
    return seen


def _earlier_ends(threads: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    seen: Dict[str, int] = {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in threads:
        agent = row.get("agent_id")
        if row["kind"] != THREAD_AGENT or not agent:
            continue
        seen[agent] = seen.get(agent, 0) + 1
        if seen[agent] > 1 and agent not in out and row["ended_at"] is not None and row["status"] not in (model.STATUS_RUNNING, STATUS_UNKNOWN):
            out[agent] = row
    return out


def _decide_parked(conn: Any, conv_id: int, agent: str, row: Dict[str, Any], facts: AgentFacts) -> None:
    alive = facts.verdict(agent)
    if alive is True:
        row.update(status=STATUS_PARKED, status_reason=REASON_PARKED_ALIVE)
    elif alive is None:
        row.update(status=STATUS_UNKNOWN, status_reason=REASON_PARKED_UNMEASURED)
    else:
        found = conn.execute(_PARKED_END, (conv_id, agent)).fetchone()
        row.update(status=(found[1] if found else None) or "done", status_reason=REASON_PARKED_GONE, ended_at=found[0] if found else None, parked=False)


def last_seen(bound: Optional[datetime], path: str, now: datetime, process_started_at: Optional[datetime]) -> Optional[datetime]:
    if bound is not None and quiet_state(bound, now, process_started_at) is None:
        return bound
    return _tail_activity(path) or bound


def judged_quiet(sign: Tuple[Optional[datetime], bool, str], now: datetime, process_started_at: Optional[datetime]) -> Tuple[Optional[datetime], Optional[Tuple[str, str]]]:
    bound, _closed, path = sign
    seen = last_seen(bound, path, now, process_started_at)
    return seen, (quiet_state(seen, now, process_started_at) if seen is not None else None)


def _keep_earlier_end(row: Dict[str, Any], earlier: Dict[str, Any]) -> None:
    row.update(status=earlier["status"], status_reason=REASON_FILE_MISSING, end_off=earlier["end_off"], end_file_key=earlier["end_file_key"], ended_at=earlier["ended_at"])


def _judge_quiet(row: Dict[str, Any], sign: Tuple[Optional[datetime], bool, str], now: datetime, facts: AgentFacts) -> None:
    seen, quiet = judged_quiet(sign, now, facts.process_started_at)
    if seen is None:
        return
    row.update(status=quiet[0], status_reason=quiet[1]) if quiet else row.update(status_reason=REASON_NO_END)


def _parked_stands(conn: Any, conv_id: int, agent: str, sign: Optional[Tuple[Optional[datetime], bool, str]]) -> bool:
    found = conn.execute(_PARKED_END, (conv_id, agent)).fetchone()
    parked_at = model.parse_time(found[0]) if found else None
    seen = (_tail_activity(sign[2]) or sign[0]) if sign is not None else None
    return parked_at is None or seen is None or activity_rule.end_covers_activity(parked_at, seen)


def _judge_cut_launches(conn: Any, conv_id: int, threads: List[Dict[str, Any]], now: datetime, facts: AgentFacts) -> None:
    open_calls = [r for r in threads if r["kind"] == THREAD_AGENT and not r.get("agent_id") and r["status"] == model.STATUS_RUNNING
                  and r.get("tool_use_id") and "status_reason" not in r]
    if not open_calls:
        return
    by_call = index_unlaunched.files_by_call(conn, conv_id)
    signs = latest_signs(conn, conv_id, list(by_call.values())) if by_call else {}
    for row in open_calls:
        key = by_call.get(row["tool_use_id"])
        if key in signs:
            _judge_quiet(row, signs[key], now, facts)


def judge_open(conn: Any, conv_id: int, threads: List[Dict[str, Any]], now: datetime, facts: AgentFacts) -> None:
    _judge_cut_launches(conn, conv_id, threads, now, facts)
    waiting = {agent: row for agent, row in _newest_rows(threads).items()
               if row["status"] == model.STATUS_RUNNING and (row["parked"] or "status_reason" not in row)}
    if not waiting:
        return
    signs = latest_signs(conn, conv_id, list(waiting))
    earlier = _earlier_ends(threads)
    for agent, row in waiting.items():
        if row["parked"]:
            if _parked_stands(conn, conv_id, agent, signs.get(agent)):
                _decide_parked(conn, conv_id, agent, row, facts)
                continue
            row["parked"] = False
        if agent not in signs:
            if row.get("inherited"):
                row.update(status=STATUS_UNKNOWN, status_reason=REASON_NO_FILE)
            continue
        if agent in earlier and not Path(signs[agent][2]).exists():
            _keep_earlier_end(row, earlier[agent])
        else:
            _judge_quiet(row, signs[agent], now, facts)
