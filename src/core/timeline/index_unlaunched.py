
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from src.core.subagents import files, workflow_ends
from src.core.timeline import model

EPOCH = datetime.fromtimestamp(0, tz=timezone.utc)

_USER_AGENT_ID = re.compile(r"^[0-9a-f]+$")
_FILES = "SELECT file_id, file_key, real_path FROM files WHERE conv_id = ? AND file_kind = 'subagent' ORDER BY file_id"
_THREAD_NAMES = "SELECT agent_id, launch_agent_id, task_id FROM threads WHERE conv_id = ? AND thread_kind = 'agent'"
_FIRST_TURN = "SELECT file_id, MIN(opened_at) FROM turns WHERE file_id IN ({marks}) GROUP BY file_id"
_CHUNK = 500
_NEWEST_END = ("SELECT e.agent_key, e.end_off, e.t, e.status, e.parked, f.file_key FROM agent_ends e JOIN files f ON f.file_id = e.file_id "
               "WHERE e.conv_id = ? AND e.agent_key IN ({marks}) ORDER BY e.t")


def _unthreaded(conn: Any, conv_id: int) -> List[tuple]:
    named: Set[str] = {name for row in conn.execute(_THREAD_NAMES, (conv_id,)) for name in row if name}
    found = [r for r in conn.execute(_FILES, (conv_id,)) if r[1] not in named and _USER_AGENT_ID.match(r[1])]
    started: Dict[int, Optional[str]] = {}
    for at in range(0, len(found), _CHUNK):
        ids = [r[0] for r in found[at:at + _CHUNK]]
        started.update(conn.execute(_FIRST_TURN.format(marks=",".join("?" * len(ids))), ids))
    return [(*r, started.get(r[0])) for r in found]


def _meta_call(real_path: str, agent: str) -> Optional[str]:
    meta = files.read_meta_facts(Path(os.path.dirname(real_path)) / f"agent-{agent}.meta.json")
    call = (meta.fields or {}).get("toolUseId")
    return call if isinstance(call, str) else None


def _journal_end(real_path: str, agent: str) -> Optional[tuple]:
    folder = Path(real_path).parent
    if workflow_ends.workflow_id_of(folder) is None:
        return None
    ends, at = workflow_ends.read_journal_ends(folder)
    if agent not in ends or at is None:
        return None
    return agent, None, at.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"), ends[agent], 0, None


def _newer_end(notice: Optional[tuple], journal: Optional[tuple]) -> Optional[tuple]:
    if notice is None or journal is None:
        return journal or notice
    return journal if (model.parse_time(journal[2]) or EPOCH) > (model.parse_time(notice[2]) or EPOCH) else notice


def _row(agent: str, started: Optional[str], end: Optional[tuple]) -> Dict[str, Any]:
    row: Dict[str, Any] = {"kind": model.THREAD_AGENT, "task_id": agent, "tool_use_id": None, "start_off": 0, "end_off": None, "status": model.STATUS_RUNNING, "file_key": agent,
                           "agent_id": agent, "parked": False, "inherited": False, "end_file_key": None, "ended_at": None, "started_at": started, "later_turn": False,
                           "unlaunched": True}
    if end is not None:
        _key, end_off, at, status, parked, end_file = end
        if parked:
            row["parked"] = True
        else:
            row.update(status=status or "done", end_off=end_off, end_file_key=end_file, ended_at=at)
    return row


def files_by_call(conn: Any, conv_id: int) -> Dict[str, str]:
    named: Dict[str, str] = {}
    for _file_id, key, path, _started in _unthreaded(conn, conv_id):
        call = _meta_call(path, key)
        if call is not None:
            named[call] = key
    return named


def _newest_per_agent(candidates: List[tuple]) -> List[tuple]:
    groups: Dict[str, List[tuple]] = {}
    for found in candidates:
        groups.setdefault(found[1], []).append(found)

    def mtime(found: tuple) -> int:
        try:
            return os.stat(found[2]).st_mtime_ns
        except OSError:
            return -1

    return [group[0] if len(group) == 1 else max(group, key=mtime) for group in groups.values()]


def unlaunched_rows(conn: Any, conv_id: int) -> List[Dict[str, Any]]:
    candidates = _newest_per_agent(_unthreaded(conn, conv_id))
    if not candidates:
        return []
    calls: Set[str] = {c for (c,) in conn.execute("SELECT tool_use_id FROM threads WHERE conv_id = ? AND thread_kind = 'agent' AND tool_use_id IS NOT NULL", (conv_id,))}
    keys = [r[1] for r in candidates if _meta_call(r[2], r[1]) not in calls]
    if not keys:
        return []
    newest: Dict[str, tuple] = {}
    for found in conn.execute(_NEWEST_END.format(marks=",".join("?" * len(keys))), (conv_id, *keys)):
        newest[found[0]] = found
    return [_row(r[1], r[3], _newer_end(newest.get(r[1]), _journal_end(r[2], r[1]))) for r in candidates if r[1] in keys]
