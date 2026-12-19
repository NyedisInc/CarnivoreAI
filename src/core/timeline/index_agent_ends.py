
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import AbstractSet, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import structlog

from src.core.timeline import index_agent_copies, index_readers
from src.core.timeline.index_agent_types import EARLIEST, NOWHERE, CopyKey, End, Place, Resolved, Run, when
from src.core.timeline.model import CLOCK_SKEW, FILE_KEY_MAIN, STATUS_ABANDONED, STATUS_RUNNING, THREAD_AGENT, Kind, TimelineEvent, is_ident

log = structlog.get_logger(__name__)

ENDS_TABLE: str = "agent_ends"
SENDS_TABLE: str = "agent_sends"
TABLES: Tuple[str, ...] = (ENDS_TABLE, SENDS_TABLE)
SCOPE_ANY, SCOPE_OWN, SCOPE_OTHER = 0, 1, 2

TABLE_SQL: Tuple[str, ...] = (
    f"CREATE TABLE IF NOT EXISTS {ENDS_TABLE} (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, end_off INTEGER NOT NULL, ref TEXT NOT NULL, "
    "agent_key TEXT, tool_use_id TEXT, t TEXT, status TEXT NOT NULL, parked INTEGER NOT NULL DEFAULT 0, scope INTEGER NOT NULL DEFAULT 0, "
    "PRIMARY KEY (file_id, end_off, ref))",
    f"CREATE INDEX IF NOT EXISTS ix_agent_ends_key ON {ENDS_TABLE} (conv_id, agent_key)",
    f"CREATE INDEX IF NOT EXISTS ix_agent_ends_call ON {ENDS_TABLE} (conv_id, tool_use_id)",
    f"CREATE TABLE IF NOT EXISTS {SENDS_TABLE} (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, "
    "tool_use_id TEXT NOT NULL, PRIMARY KEY (file_id, off, tool_use_id))",
    f"CREATE INDEX IF NOT EXISTS ix_agent_sends_call ON {SENDS_TABLE} (conv_id, tool_use_id)",
)

_IN = "IN (SELECT value FROM json_each(?))"
_MAX_ROUNDS = 16
_RUNS_SQL = ("SELECT rowid, file_id, task_id, tool_use_id, launch_agent_id, start_off, started_at FROM threads INDEXED BY ix_threads_agent WHERE conv_id = ? "
             f"AND thread_kind = ? AND agent_id {_IN} UNION SELECT rowid, file_id, task_id, tool_use_id, launch_agent_id, start_off, started_at FROM threads "
             f"INDEXED BY ix_threads_call WHERE conv_id = ? AND thread_kind = ? AND tool_use_id {_IN}")
_ENDS_SQL = (f"SELECT {{columns}} FROM {ENDS_TABLE} INDEXED BY ix_agent_ends_key WHERE conv_id = ? AND agent_key {_IN} "
             f"UNION SELECT {{columns}} FROM {ENDS_TABLE} INDEXED BY ix_agent_ends_call WHERE conv_id = ? AND tool_use_id {_IN}")


def can_end_agent(event: TimelineEvent) -> bool:
    if event.kind is Kind.SUBAGENT_END:
        return True
    return event.kind is Kind.BG_END and event.data.get("bg_kind") is None and not event.data.get("workflow")


def _ident(value: object) -> Optional[str]:
    return value if isinstance(value, str) and is_ident(value) else None



def record_end(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, status: str, scope: int) -> Set[str]:
    data = event.data
    key = _ident(data.get("agent_id")) or _ident(data.get("task_id"))
    tool_use = _ident(data.get("tool_use_id"))
    ref = key or tool_use
    if ref is None:
        return set()
    conn.execute(f"INSERT OR REPLACE INTO {ENDS_TABLE} (conv_id, file_id, end_off, ref, agent_key, tool_use_id, t, status, parked, scope) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (conv_id, file_id, event.pos.offset, ref, key, tool_use, event.t,
                                                          status, int(bool(data.get("parked"))), scope))
    return {i for i in (key, tool_use) if i}


def record_send(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent) -> Set[str]:
    call = _ident(event.data.get("tool_use_id"))
    if event.data.get("name") != index_readers.SEND_TOOL or call is None:
        return set()
    if index_readers.is_send_row(event):
        return {call}
    conn.execute(f"INSERT OR IGNORE INTO {SENDS_TABLE} (conv_id, file_id, off, tool_use_id) VALUES (?, ?, ?, ?)", (conv_id, file_id, event.pos.offset, call))
    return {call}


def file_keys(conn: sqlite3.Connection, file_id: int) -> Set[str]:
    rows = conn.execute("SELECT agent_id, task_id, tool_use_id FROM threads WHERE file_id = ? AND thread_kind = ? "
                        f"UNION ALL SELECT agent_key, tool_use_id, NULL FROM {ENDS_TABLE} WHERE file_id = ? "
                        f"UNION ALL SELECT tool_use_id, NULL, NULL FROM {SENDS_TABLE} WHERE file_id = ? "
                        "UNION ALL SELECT tool_use_id, NULL, NULL FROM send_calls WHERE file_id = ?", (file_id, THREAD_AGENT, file_id, file_id, file_id))
    return {value for row in rows for value in row if value}


def drop_file(conn: sqlite3.Connection, file_id: int) -> None:
    for table in TABLES:
        conn.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))


class Closure(NamedTuple):

    runs: List[Run]
    ids: Set[str]


def _closure(conn: sqlite3.Connection, conv_id: int, keys: Set[str]) -> Closure:
    runs: List[Run] = []
    for _ in range(_MAX_ROUNDS):
        blob = json.dumps(sorted(keys))
        runs = [Run(r[0], r[1], r[2], r[3], r[4], r[5], when(r[6])) for r in conn.execute(_RUNS_SQL, (conv_id, THREAD_AGENT, blob) * 2)]
        found = {i for r in conn.execute(_ENDS_SQL.format(columns="agent_key, tool_use_id"), (conv_id, blob) * 2) for i in r if i}
        grown = keys | found | {i for run in runs for i in (run.task, run.tool_use, run.agent) if i}
        if grown == keys:
            return Closure(runs, keys)
        keys = grown
    log.warning("timeline_agent_closure_capped", conv_id=conv_id, rounds=_MAX_ROUNDS, ids=len(keys))
    return Closure(runs, keys)


def _end_rows(conn: sqlite3.Connection, conv_id: int, keys: Set[str]) -> List[End]:
    blob = json.dumps(sorted(keys))
    rows = conn.execute(_ENDS_SQL.format(columns="file_id, end_off, agent_key, tool_use_id, t, status, parked, scope"), (conv_id, blob) * 2)
    return [End(r[0], r[1], r[2], r[3], r[4], r[5], bool(r[6]), r[7]) for r in rows]


def _places(conn: sqlite3.Connection, file_ids: Set[int]) -> Dict[int, Place]:
    rows = conn.execute(f"SELECT file_id, file_key, real_path FROM files WHERE file_id {_IN}", (json.dumps(sorted(file_ids)),))
    return {file_id: (int(key != FILE_KEY_MAIN), key, path) for file_id, key, path in rows}


def _known(conn: sqlite3.Connection, conv_id: int, calls: Set[str]) -> Tuple[Set[str], Set[str]]:
    blob = json.dumps(sorted(calls))
    launches = {r[0] for r in conn.execute(f"SELECT tool_use_id FROM threads INDEXED BY ix_threads_call WHERE conv_id = ? AND thread_kind = ? AND tool_use_id {_IN}",
                                           (conv_id, THREAD_AGENT, blob))}
    sends = {r[0] for r in conn.execute(f"SELECT tool_use_id FROM send_calls INDEXED BY ix_send_calls_conv_call WHERE conv_id = ? AND tool_use_id {_IN} "
                                        f"UNION SELECT tool_use_id FROM {SENDS_TABLE} INDEXED BY ix_agent_sends_call WHERE conv_id = ? AND tool_use_id {_IN}",
                                        (conv_id, blob, conv_id, blob))}
    return launches, sends


def _launch_order(run: Run) -> Tuple[datetime, Place, int]:
    return (run.started or EARLIEST, run.place, run.start_off)


def _in_scope(end: End, run: Run) -> bool:
    if end.scope == SCOPE_ANY:
        return True
    same_file = end.file_id == run.file_id
    if end.scope == SCOPE_OWN:
        return same_file
    return not same_file and end.place[1] != run.place[1]


def _target(end: End, by_call: Dict[str, List[Run]], by_agent: Dict[str, List[Run]], launches: Set[str], sends: Set[str]) -> Optional[Run]:
    if end.tool_use and end.tool_use in launches:
        found = [run for run in by_call.get(end.tool_use, []) if _in_scope(end, run)]
        own = [run for run in found if run.file_id == end.file_id]
        return (own or found)[0] if found else None
    if end.tool_use and end.tool_use not in sends:
        return None
    runs = [run for run in by_agent.get(end.key or "", []) if _in_scope(end, run)]
    if any(run.file_id == end.file_id for run in runs):
        runs = [run for run in runs if run.file_id == end.file_id or run.place[1] != end.place[1]]
    if not runs:
        return None
    at = when(end.t)
    before = [run for run in runs if _launched_before(run, end, at)]
    near = [run for run in runs if _launched_within_skew(run, end, at)]
    return before[-1] if before else near[0] if near else runs[0]


def _launched_before(run: Run, end: End, at: Optional[datetime]) -> bool:
    if run.file_id == end.file_id:
        return run.start_off < end.end_off
    return at is None or run.started is None or run.started < at


def _launched_within_skew(run: Run, end: End, at: Optional[datetime]) -> bool:
    return run.file_id != end.file_id and at is not None and run.started is not None and run.started <= at + CLOCK_SKEW


def _latest(end: End) -> Tuple[datetime, Place, int]:
    return (when(end.t) or EARLIEST, end.place, end.end_off)


def _rank(run: Run, end: End) -> Tuple[bool, Tuple[datetime, Place, int]]:
    return (end.file_id == run.file_id, _latest(end))


def _best(run: Run, ends: Sequence[End], sends: Set[str]) -> Resolved:
    real = [end for end in ends if not end.parked]
    recorded = [end for end in real if end.status != STATUS_ABANDONED]
    real = recorded or ([] if run.agent else real)
    if not real:
        return Resolved(None, None, None, STATUS_RUNNING, any(end.parked for end in ends), run.agent)
    lifecycles: Dict[Optional[str], List[End]] = {}
    for end in real:
        lifecycles.setdefault(end.tool_use if end.tool_use in sends else None, []).append(end)
    newest = max(lifecycles.values(), key=lambda group: max(_latest(end) for end in group))
    best = max(newest, key=lambda e: _rank(run, e))
    return Resolved(best.file_id, best.end_off, best.t, best.status, False, run.agent)


def _named(runs: Sequence[Run], ends: Iterable[End]) -> List[Run]:
    by_call: Dict[str, List[End]] = {}
    for end in ends:
        if end.tool_use and end.key:
            by_call.setdefault(end.tool_use, []).append(end)
    out = []
    for run in runs:
        named = [end for end in by_call.get(run.tool_use or "", []) if _in_scope(end, run)]
        agent = run.agent or (max(named, key=lambda e: _rank(run, e)).key if named else None)
        out.append(run._replace(agent=agent))
    return out


def assign(runs: Sequence[Run], ends: Iterable[End], launches: Set[str], sends: Set[str],
           prefixes: Mapping[CopyKey, AbstractSet[FrozenSet[int]]] = {}) -> Dict[int, Resolved]:
    ends = list(ends)
    ordered = sorted(_named(runs, ends), key=_launch_order)
    by_call: Dict[str, List[Run]] = {}
    by_agent: Dict[str, List[Run]] = {}
    for run in ordered:
        if run.tool_use:
            by_call.setdefault(run.tool_use, []).append(run)
        for name in dict.fromkeys(i for i in (run.agent, run.task) if i):
            by_agent.setdefault(name, []).append(run)
    mine: Dict[int, List[End]] = {run.rowid: [] for run in ordered}
    for end in ends:
        target = _target(end, by_call, by_agent, launches, sends)
        if target is not None:
            mine[target.rowid].append(end)
    return index_agent_copies.share_between_copies(ordered, {run.rowid: _best(run, mine[run.rowid], sends) for run in ordered}, prefixes)


def resolve(conn: sqlite3.Connection, conv_id: int, keys: Set[str]) -> None:
    if not keys:
        return
    found = _closure(conn, conv_id, set(keys))
    if not found.runs:
        return
    ends = _end_rows(conn, conv_id, found.ids)
    places = _places(conn, {r.file_id for r in found.runs} | {e.file_id for e in ends})
    ends = [e._replace(place=places.get(e.file_id, NOWHERE)) for e in ends]
    runs = _named([r._replace(place=places.get(r.file_id, NOWHERE)) for r in found.runs], ends)
    launches, sends = _known(conn, conv_id, {end.tool_use for end in ends if end.tool_use})
    for rowid, got in assign(runs, ends, launches, sends, index_agent_copies.proved_copies(conn, runs, ends, sends)).items():
        conn.execute("UPDATE threads SET end_file_id = ?1, end_off = ?2, ended_at = ?3, status = ?4, parked = ?5, agent_id = ?6 WHERE rowid = ?7 AND "
                     "(end_file_id IS NOT ?1 OR end_off IS NOT ?2 OR ended_at IS NOT ?3 OR status IS NOT ?4 OR parked IS NOT ?5 OR agent_id IS NOT ?6)",
                     (got.end_file, got.end_off, got.ended_at, got.status, int(got.parked), got.agent, rowid))
