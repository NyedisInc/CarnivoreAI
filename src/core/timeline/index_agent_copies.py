
from __future__ import annotations

import sqlite3
from typing import AbstractSet, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from src.core.timeline import index_copies
from src.core.timeline.index_agent_types import EARLIEST, CopyKey, End, Resolved, Run, when
from src.core.timeline.model import STATUS_ABANDONED, STATUS_RUNNING, THREAD_AGENT


def copy_key(run: Run) -> CopyKey:
    return (run.tool_use, run.place[1], run.start_off)


def copy_groups(runs: Sequence[Run]) -> List[List[Run]]:
    groups: Dict[CopyKey, List[Run]] = {}
    for run in runs:
        if run.tool_use:
            groups.setdefault(copy_key(run), []).append(run)
    return [group for group in groups.values() if len({run.file_id for run in group}) >= 2]


def share_between_copies(runs: Sequence[Run], resolved: Dict[int, Resolved], prefixes: Mapping[CopyKey, AbstractSet[FrozenSet[int]]] = {}) -> Dict[int, Resolved]:
    out = dict(resolved)
    for group in copy_groups(runs):
        proved = prefixes.get(copy_key(group[0]), frozenset())
        for run in group:
            kin = [other for other in group if other.file_id == run.file_id or frozenset((other.file_id, run.file_id)) in proved]
            pick = best_copy(kin, resolved)
            parked = any(resolved[other.rowid].parked for other in kin)
            own = resolved[run.rowid]
            if pick is not None:
                got = resolved[pick.rowid]
            elif own.status == STATUS_ABANDONED:
                got = Resolved(None, None, None, STATUS_RUNNING, False, next((resolved[other.rowid].agent for other in kin if resolved[other.rowid].agent), None))
            else:
                got = own
            out[run.rowid] = got._replace(parked=got.parked or (parked and pick is None), agent=own.agent or got.agent)
    return out


def best_copy(kin: Sequence[Run], resolved: Dict[int, Resolved]) -> Optional[Run]:
    ended = [other for other in kin if resolved[other.rowid].status != STATUS_RUNNING]
    recorded = [other for other in ended if resolved[other.rowid].status != STATUS_ABANDONED]
    if recorded:
        ended = recorded
    elif any(resolved[other.rowid].agent for other in kin):
        ended = []
    return max(ended, key=lambda other: (when(resolved[other.rowid].ended_at) or EARLIEST, resolved[other.rowid].end_off or 0, other.place)) if ended else None


def copy_keys(conn: sqlite3.Connection, conv_id: int, file_id: int) -> Set[str]:
    rows = conn.execute("SELECT DISTINCT a.tool_use_id FROM threads a JOIN files fa ON fa.file_id = a.file_id "
                        "JOIN threads b INDEXED BY ix_threads_call ON b.conv_id = a.conv_id AND b.tool_use_id = a.tool_use_id AND b.start_off = a.start_off "
                        "AND b.file_id <> a.file_id AND b.thread_kind = a.thread_kind JOIN files fb ON fb.file_id = b.file_id AND fb.file_key = fa.file_key "
                        "WHERE a.conv_id = ? AND a.file_id = ? AND a.thread_kind = ? AND a.tool_use_id IS NOT NULL", (conv_id, file_id, THREAD_AGENT))
    return {row[0] for row in rows}


def _guess_only_calls(ends: Sequence[End]) -> Set[str]:
    seen: Dict[str, bool] = {}
    for end in ends:
        if end.tool_use:
            seen[end.tool_use] = seen.get(end.tool_use, True) and end.status == STATUS_ABANDONED
    return {call for call, only_guess in seen.items() if only_guess}


def _guess_met_a_result(group: Sequence[Run], guess_only: Set[str]) -> bool:
    return group[0].tool_use in guess_only and len({bool(run.agent) for run in group}) > 1


def _last_turn_start(conn: sqlite3.Connection, file_id: int) -> int:
    row = conn.execute("SELECT MAX(start_off) FROM turns WHERE file_id = ?", (file_id,)).fetchone()
    return row[0] or 0


def proved_copies(conn: sqlite3.Connection, runs: Sequence[Run], ends: Sequence[End], sends: AbstractSet[str] = frozenset()) -> Dict[CopyKey, Set[FrozenSet[int]]]:
    stretches: List[Tuple[CopyKey, Set[int], int, int]] = []
    spans: Dict[int, Tuple[int, int]] = {}
    guess_only = _guess_only_calls(ends)
    for group in copy_groups(runs):
        files = {run.file_id for run in group}
        call, agents = group[0].tool_use, {run.agent for run in group if run.agent}
        hi = max((end.end_off for end in ends if end.file_id in files and (end.tool_use == call or (end.key in agents and (end.tool_use is None or end.tool_use in sends)))), default=0)
        lo = min(run.start_off for run in group)
        if _guess_met_a_result(group, guess_only):
            hi = max(hi, *(_last_turn_start(conn, fid) + 1 for fid in files))
        stretches.append((copy_key(group[0]), files, lo, hi))
        for fid in files:
            known = spans.get(fid, (lo, hi))
            spans[fid] = (min(known[0], lo), max(known[1], hi))
    reader = index_copies.TurnReader(conn, spans)
    return {key: index_copies.prefix_pairs(reader, files, lo, hi) for key, files, lo, hi in stretches}
