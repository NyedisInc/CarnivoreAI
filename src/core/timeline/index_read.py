
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

import structlog

from src.core.safe_io.readonly_db import connect_readonly
from src.core.pipeline import plugin_db
from src.core.subagents import activity_rule
from src.core.timeline import index_resume, index_unlaunched
from src.core.timeline.agent_facts import AgentFacts
from src.core.timeline.model import FILE_KEY_MAIN, NO_TURN_BOUND
from src.core.timeline.plugin import TIMELINE

log = structlog.get_logger(__name__)

DEFAULT_TURNS: int = 20
MAX_TURNS: int = 200
MAX_WANTED_TURNS: int = MAX_TURNS - 1
MAX_THREADS: int = 500
MAX_CALL_ROWS: int = 2000


def _head(include_inherited: bool, alias: str = "") -> str:
    return "" if include_inherited else f" AND {alias + '.' if alias else ''}inherited = 0"


class TurnSpan(NamedTuple):

    turn: int
    start_off: int
    end_off: int


@contextmanager
def _open(state_dir: Path) -> Iterator[Optional[sqlite3.Connection]]:
    path = plugin_db.db_path(state_dir, TIMELINE)
    if not path.exists():
        yield None
        return
    try:
        conn = connect_readonly(path, timeout=5.0)
    except sqlite3.Error as exc:
        log.warning("timeline_index_unreadable", error=type(exc).__name__)
        yield None
        return
    with closing(conn):
        yield conn


def _main_file(conn: sqlite3.Connection, conv: str) -> Optional[tuple]:
    return conn.execute("SELECT f.file_id, f.conv_id, f.indexed_to, f.gone FROM files f JOIN convs c ON c.conv_id = f.conv_id "
                        "WHERE c.conv = ? AND f.file_key = ? ORDER BY f.file_id LIMIT 1", (conv, FILE_KEY_MAIN)).fetchone()


def indexed_percent(state_dir: Path, conv: str, size: int) -> Optional[int]:
    try:
        with _open(state_dir) as conn:
            row = _main_file(conn, conv) if conn is not None else None
    except sqlite3.Error as exc:
        log.debug("timeline_index_no_tables", error=type(exc).__name__)
        return None
    if row is None:
        return None
    return 100 if size <= 0 else min(100, row[2] * 100 // size)


def file_copies(state_dir: Path, conv: str) -> Optional[Dict[str, List[int]]]:
    try:
        with _open(state_dir) as conn:
            if conn is None:
                return None
            rows = conn.execute("SELECT f.file_key, f.indexed_to FROM files f JOIN convs c ON c.conv_id = f.conv_id WHERE c.conv = ?", (conv,)).fetchall()
    except sqlite3.Error as exc:
        log.debug("timeline_index_no_tables", error=type(exc).__name__)
        return None
    copies: Dict[str, List[int]] = {}
    for key, done in rows:
        copies.setdefault(key, []).append(done)
    return {key: sorted(done, reverse=True) for key, done in copies.items()} or None


def file_progress(state_dir: Path, conv: str) -> Optional[Dict[str, int]]:
    copies = file_copies(state_dir, conv)
    return None if copies is None else {key: done[0] for key, done in copies.items()}


def turns_before(state_dir: Path, conv: str, before_turn: Optional[int], limit: int = DEFAULT_TURNS,
                 include_inherited: bool = False) -> Optional[List[TurnSpan]]:
    limit = max(1, min(limit, MAX_TURNS))
    try:
        with _open(state_dir) as conn:
            row = _main_file(conn, conv) if conn is not None else None
            if row is None:
                return None
            found = conn.execute("SELECT turn, start_off, end_off FROM turns WHERE file_id = ? AND turn < ?" + _head(include_inherited) +
                                 " ORDER BY turn DESC LIMIT ?", (row[0], before_turn if before_turn is not None else NO_TURN_BOUND, limit))
            return [TurnSpan(*r) for r in found]
    except sqlite3.Error as exc:
        log.debug("timeline_index_no_tables", error=type(exc).__name__)
        return None


def turn_rows(state_dir: Path, conv: str, before: Optional[int], limit: int,
              include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    limit = max(1, min(limit, MAX_TURNS))
    try:
        with _open(state_dir) as conn:
            row = _main_file(conn, conv) if conn is not None else None
            if row is None:
                return None
            cursor = conn.execute("SELECT turn, start_off, end_off, opened_at, ended_at, end_via, end_kind, origin, plain, calls, "
                                  "top_tools, replies, bytes FROM turns WHERE file_id = ? AND turn < ?" + _head(include_inherited) +
                                  " ORDER BY turn DESC LIMIT ?",
                                  (row[0], before if before is not None else NO_TURN_BOUND, limit))
            names = [d[0] for d in cursor.description]
            out = []
            for values in cursor:
                item = dict(zip(names, values))
                item["top_tools"] = json.loads(item["top_tools"]) if item["top_tools"] else {}
                item["plain"] = None if item["plain"] is None else bool(item["plain"])
                out.append(item)
            return out
    except sqlite3.Error as exc:
        log.debug("timeline_index_no_tables", error=type(exc).__name__)
        return None


_THREAD_SELECT = ("SELECT t.thread_kind, t.task_id, t.tool_use_id, t.start_off, t.end_off, t.status, f.file_key, t.agent_id, t.parked, t.inherited, e.file_key, t.ended_at, t.started_at, "
                  "EXISTS (SELECT 1 FROM turns u WHERE u.file_id = t.file_id AND u.turn > t.start_off AND u.start_off > t.start_off) "
                  "FROM threads t JOIN files f ON f.file_id = t.file_id LEFT JOIN files e ON e.file_id = t.end_file_id ")
_THREAD_NAMES = ("kind", "task_id", "tool_use_id", "start_off", "end_off", "status", "file_key", "agent_id", "parked", "inherited", "end_file_key", "ended_at", "started_at", "later_turn")


def _thread_dict(row: tuple) -> Dict[str, Any]:
    made = dict(zip(_THREAD_NAMES, row))
    made["parked"], made["inherited"], made["later_turn"] = bool(made["parked"]), bool(made["inherited"]), bool(made["later_turn"])
    return made


_AGENT_KINDS = ("agent", "workflow")


_WOKEN = (_THREAD_SELECT + "JOIN files a ON a.conv_id = t.conv_id AND a.file_kind = 'subagent' AND a.file_key = t.agent_id "
          "JOIN turns u ON u.file_id = a.file_id AND u.turn = (SELECT MAX(turn) FROM turns WHERE file_id = a.file_id) "
          "WHERE t.conv_id = ?{head} AND t.thread_kind = 'agent' AND t.status <> 'running' AND t.ended_at IS NOT NULL AND t.start_off < ? "
          "AND (julianday(MAX(u.opened_at, COALESCE(u.ended_at, u.opened_at))) - julianday(t.ended_at)) * 86400.0 > ? ORDER BY t.start_off DESC LIMIT ?")


def _woken_old_agents(conn: sqlite3.Connection, conv_id: int, include_inherited: bool, below: int) -> List[Dict[str, Any]]:
    skew = activity_rule.CLOCK_SKEW.total_seconds()
    rows = conn.execute(_WOKEN.format(head=_head(include_inherited, "t")), (conv_id, below, skew, MAX_THREADS))
    unique = {(row["task_id"], row["start_off"]): row for row in map(_thread_dict, rows)}
    return list(unique.values())


def _threads_with_limits(conn: sqlite3.Connection, conv_id: int, include_inherited: bool) -> Tuple[List[Dict[str, Any]], bool]:
    marks = ",".join("?" * len(_AGENT_KINDS))
    base = _THREAD_SELECT + f"WHERE t.conv_id = ?{_head(include_inherited, 't')} AND t.thread_kind "
    agents = [_thread_dict(r) for r in conn.execute(base + f"IN ({marks}) ORDER BY t.start_off DESC LIMIT ?", (conv_id, *_AGENT_KINDS, MAX_THREADS))]
    capped = len(agents) >= MAX_THREADS
    oldest = agents[-1]["start_off"] if agents else 0
    if capped:
        agents.extend(_thread_dict(r) for r in conn.execute(
            base + f"IN ({marks}) AND t.status = 'running' AND t.start_off < ? ORDER BY t.start_off DESC LIMIT ?", (conv_id, *_AGENT_KINDS, oldest, MAX_THREADS)))
    if capped:
        agents.extend(_woken_old_agents(conn, conv_id, include_inherited, oldest))
    others = [_thread_dict(r) for r in conn.execute(base + f"NOT IN ({marks}) ORDER BY t.start_off DESC LIMIT ?", (conv_id, *_AGENT_KINDS, MAX_THREADS))]
    return sorted(agents + others, key=lambda row: row["start_off"], reverse=True), capped


def thread_rows(state_dir: Path, conv: str, include_inherited: bool = False, now: Optional[datetime] = None,
                facts: Optional[AgentFacts] = None) -> Optional[Dict[str, Any]]:
    try:
        with _open(state_dir) as conn:
            if conn is None:
                return None
            known = conn.execute("SELECT conv_id FROM convs WHERE conv = ?", (conv,)).fetchone()
            if known is None:
                return None
            capped = False
            if facts is None:
                found = conn.execute(_THREAD_SELECT + "WHERE t.conv_id = ?" + _head(include_inherited, "t") + " ORDER BY t.start_off DESC LIMIT ?", (known[0], MAX_THREADS))
                threads = [_thread_dict(r) for r in found]
            else:
                threads, capped = _threads_with_limits(conn, known[0], include_inherited)
            if facts is not None:
                threads.extend(index_unlaunched.unlaunched_rows(conn, known[0]))
            index_resume.reopen_resumed(conn, known[0], threads, now or datetime.now(timezone.utc), facts)
            todo = conn.execute("SELECT off, data FROM markers WHERE conv_id = ? AND kind = 'todo' ORDER BY off DESC LIMIT 1",
                                (known[0],)).fetchone()
            answer = {"threads": threads, "todo": {"off": todo[0], **(json.loads(todo[1]) if todo[1] else {})} if todo else None}
            if facts is not None:
                answer["agents_capped"] = capped
            return answer
    except sqlite3.Error as exc:
        log.debug("timeline_index_no_tables", error=type(exc).__name__)
        return None


def _call_rows(state_dir: Path, conv: str, select: str, limit: int, args: Tuple[Any, ...] = ()) -> Optional[List[tuple]]:
    limit = max(1, min(limit, MAX_CALL_ROWS))
    try:
        with _open(state_dir) as conn:
            row = _main_file(conn, conv) if conn is not None else None
            return None if row is None else conn.execute(select, (row[0], *args, limit)).fetchall()
    except sqlite3.Error as exc:
        log.debug("timeline_index_no_tables", error=type(exc).__name__)
        return None


def todo_calls(state_dir: Path, conv: str, limit: int = MAX_CALL_ROWS, include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    rows = _call_rows(state_dir, conv, "SELECT off, start_off, t, tool, task_id, status, items, whole, statuses, res_start, res_off, inherited "
                      f"FROM todo_calls WHERE file_id = ?{_head(include_inherited)} ORDER BY off DESC, n DESC LIMIT ?", limit)
    if rows is None:
        return None
    return [{"off": off, "start_off": start, "t": t, "tool": tool, "task_id": task, "status": status, "items": items, "whole": bool(whole),
             "statuses": statuses.split(",") if statuses else None, "res_start": res_start, "res_off": res_off, "inherited": bool(head)}
            for off, start, t, tool, task, status, items, whole, statuses, res_start, res_off, head in rows]


def harness_prompts(state_dir: Path, conv: str, limit: int = MAX_CALL_ROWS, include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    rows = _call_rows(state_dir, conv, "SELECT off, start_off, t, shape, source, inherited FROM harness_prompts "
                      f"WHERE file_id = ?{_head(include_inherited)} ORDER BY off DESC LIMIT ?", limit)
    return None if rows is None else [{"off": off, "start_off": start, "t": t, "shape": shape, "source": source, "inherited": bool(head)}
                                      for off, start, t, shape, source, head in rows]


def timer_calls(state_dir: Path, conv: str, limit: int = MAX_CALL_ROWS, include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    rows = _call_rows(state_dir, conv, "SELECT off, start_off, t, tool, tool_use_id, res_start, res_off, ok, inherited FROM timer_calls "
                      f"WHERE file_id = ?{_head(include_inherited)} ORDER BY off DESC, n DESC LIMIT ?", limit)
    return None if rows is None else [
        {"off": off, "start_off": start, "t": t, "tool": tool, "tool_use_id": call, "res_start": res_start, "res_off": res_off,
         "ok": None if ok is None else bool(ok), "inherited": bool(head)} for off, start, t, tool, call, res_start, res_off, ok, head in rows]


_PROMPT_COLUMNS = "p.off, p.start_off, p.t, p.turn, p.origin, p.origin_source, p.typed, p.chars, p.side, p.inherited"
_PROMPT_NAMES = ("off", "start_off", "t", "turn", "origin", "origin_source", "typed", "chars", "side", "inherited")
_TURN_COLUMNS = ("u.start_off, u.end_off, u.ended_off, u.ended_at, u.end_via, u.end_kind, u.replies, u.reply_msg, u.reply_start, u.reply_off, "
                 "u.reply_final, u.reply_anon")
_TURN_NAMES = ("turn_start", "turn_end_off", "ended_off", "ended_at", "end_via", "end_kind", "replies", "reply_msg", "reply_start", "reply_off",
               "reply_final", "reply_anon")


def _prompt_filter(typed: Optional[bool], origins: Optional[Sequence[str]]) -> Tuple[str, Tuple[Any, ...]]:
    sql, params = "", ()
    if typed:
        sql += " AND p.typed = 1"
    if origins is not None:
        sql += " AND p.origin IN (" + ",".join("?" * len(origins)) + ")"
        params = tuple(origins)
    return sql, params


def _prompt_dict(names: Tuple[str, ...], row: tuple) -> Dict[str, Any]:
    made = dict(zip(names, row))
    for flag in ("typed", "side", "inherited", "reply_final", "reply_anon"):
        if flag in made and made[flag] is not None:
            made[flag] = bool(made[flag])
    return made


def prompts(state_dir: Path, conv: str, typed: Optional[bool] = None, origins: Optional[Sequence[str]] = None,
            limit: int = MAX_CALL_ROWS, include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    extra, params = _prompt_filter(typed, origins)
    rows = _call_rows(state_dir, conv, f"SELECT {_PROMPT_COLUMNS} FROM prompts p WHERE p.file_id = ?{_head(include_inherited, 'p')}{extra} "
                      "ORDER BY p.off DESC, p.n DESC LIMIT ?", limit, params)
    return None if rows is None else [_prompt_dict(_PROMPT_NAMES, r) for r in rows]


def prompt_turns(state_dir: Path, conv: str, origins: Optional[Sequence[str]] = None, limit: int = MAX_CALL_ROWS,
                 include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    extra, params = _prompt_filter(None, origins)
    rows = _call_rows(state_dir, conv, f"SELECT {_PROMPT_COLUMNS}, {_TURN_COLUMNS} FROM prompts p LEFT JOIN turns u ON u.file_id = p.file_id "
                      f"AND u.turn = p.turn WHERE p.file_id = ? AND p.side = 0{_head(include_inherited, 'p')}{extra} "
                      "ORDER BY p.off DESC, p.n DESC LIMIT ?", limit, params)
    return None if rows is None else [_prompt_dict((*_PROMPT_NAMES, *_TURN_NAMES), r) for r in rows]


def send_calls(state_dir: Path, conv: str, limit: int = MAX_CALL_ROWS, include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    rows = _call_rows(state_dir, conv, "SELECT off, start_off, t, tool_use_id, res_off, res_start, ok, success, side, inherited FROM send_calls "
                      f"WHERE file_id = ?{_head(include_inherited)} ORDER BY off DESC, n DESC LIMIT ?", limit)
    return None if rows is None else [
        {"off": off, "start_off": start, "t": t, "tool_use_id": call, "res_off": res_off, "res_start": res_start,
         "ok": None if ok is None else bool(ok), "success": None if success is None else bool(success), "side": bool(side),
         "inherited": bool(head)} for off, start, t, call, res_off, res_start, ok, success, side, head in rows]


def skill_fires(state_dir: Path, conv: str, limit: int = MAX_CALL_ROWS, include_inherited: bool = False) -> Optional[List[Dict[str, Any]]]:
    rows = _call_rows(state_dir, conv, "SELECT off, start_off, t, source, name, inherited FROM skill_fires "
                      f"WHERE file_id = ?{_head(include_inherited)} ORDER BY off DESC, n DESC LIMIT ?", limit)
    return None if rows is None else [{"off": off, "start_off": start, "t": t, "source": source, "name": name, "inherited": bool(head)}
                                      for off, start, t, source, name, head in rows]
