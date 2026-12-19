
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, Iterable, Mapping, Optional, Set

import structlog

from src.core.pipeline.contract import CURSORS_TABLE
from src.core.timeline import index_agent_copies, index_agent_ends, index_calls, index_readers, model
from src.core.timeline.identifiers import AGENT_TOOLS
from src.core.timeline.model import Kind, TimelineEvent, is_ident

log = structlog.get_logger(__name__)

SCHEMA_VERSION: int = model.SCHEMA_VERSION

THREAD_AGENT, THREAD_WORKFLOW, THREAD_SHELL, THREAD_MONITOR = model.THREAD_AGENT, model.THREAD_WORKFLOW, model.THREAD_SHELL, model.THREAD_MONITOR
THREAD_KINDS = model.THREAD_KINDS
STATUS_RUNNING: str = model.STATUS_RUNNING
THREAD_END_STATUSES = model.END_STATUSES
STATUS_OTHER: str = "other"
MARKER_GONE: str = "gone"
MARKER_KINDS: Mapping[Kind, str] = {Kind.COMPACTION: "compaction", Kind.CONVERSATION_SWITCH: "switch",
                                    Kind.SUPPRESSED: "suppressed", Kind.TODO: "todo"}
TOOL_COUNTS_MAX: int = 16

_TABLES = (
    "CREATE TABLE IF NOT EXISTS convs (conv_id INTEGER PRIMARY KEY, conv TEXT NOT NULL UNIQUE, family TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS files (file_id INTEGER PRIMARY KEY, conv_id INTEGER NOT NULL, real_path TEXT NOT NULL UNIQUE, "
    "file_key TEXT NOT NULL, file_kind TEXT NOT NULL, last_serial TEXT, indexed_to INTEGER NOT NULL DEFAULT 0, "
    "gone INTEGER NOT NULL DEFAULT 0, inherited_start INTEGER NOT NULL DEFAULT 0, inherited_end INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS turns (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, turn INTEGER NOT NULL, "
    "start_off INTEGER NOT NULL, end_off INTEGER NOT NULL, opened_at TEXT, ended_at TEXT, end_via TEXT, end_kind TEXT, "
    "origin TEXT, plain INTEGER, calls INTEGER NOT NULL DEFAULT 0, top_tools TEXT, replies INTEGER NOT NULL DEFAULT 0, "
    "bytes INTEGER NOT NULL DEFAULT 0, " + index_readers.TURN_COLUMNS + ", inherited INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (file_id, turn))",
    "CREATE TABLE IF NOT EXISTS threads (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, thread_kind TEXT NOT NULL, "
    "task_id TEXT NOT NULL, tool_use_id TEXT, start_off INTEGER NOT NULL, end_off INTEGER, status TEXT NOT NULL, "
    "agent_id TEXT, parked INTEGER NOT NULL DEFAULT 0, inherited INTEGER NOT NULL DEFAULT 0, end_file_id INTEGER, started_at TEXT, ended_at TEXT, launch_agent_id TEXT, "
    "PRIMARY KEY (file_id, thread_kind, task_id))",
    "CREATE TABLE IF NOT EXISTS markers (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, "
    "kind TEXT NOT NULL, data TEXT, PRIMARY KEY (file_id, off, kind))",
    "CREATE INDEX IF NOT EXISTS ix_turns_conv ON turns (conv_id, start_off)",
    "CREATE INDEX IF NOT EXISTS ix_threads_conv ON threads (conv_id, start_off)",
    "CREATE INDEX IF NOT EXISTS ix_threads_agent ON threads (conv_id, agent_id)",
    "CREATE INDEX IF NOT EXISTS ix_threads_call ON threads (conv_id, tool_use_id)",
    "CREATE INDEX IF NOT EXISTS ix_markers_conv ON markers (conv_id, off)",
    *index_calls.CALL_TABLE_SQL,
    *index_readers.READER_TABLE_SQL,
    *index_agent_ends.TABLE_SQL,
)


def _start_over(conn: sqlite3.Connection, from_version: int) -> None:
    log.info("timeline_index_start_over", from_version=from_version, to_version=SCHEMA_VERSION)
    for table in (*index_calls.CALL_TABLES, *index_readers.READER_TABLES, "markers", "threads", *index_agent_ends.TABLES, "turns", "files", "convs"):
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.execute(f"DELETE FROM {CURSORS_TABLE}")


def migrate(conn: sqlite3.Connection, from_version: int) -> None:
    if from_version >= 1:
        _start_over(conn, from_version)
    for statement in _TABLES:
        conn.execute(statement)


def conv_id_of(conn: sqlite3.Connection, conv: str, family: str) -> int:
    conn.execute("INSERT OR IGNORE INTO convs (conv, family) VALUES (?, ?)", (conv, family))
    return conn.execute("SELECT conv_id FROM convs WHERE conv = ?", (conv,)).fetchone()[0]


def file_row(conn: sqlite3.Connection, real_path: str) -> Optional[tuple]:
    return conn.execute("SELECT file_id, conv_id, indexed_to, gone, last_serial FROM files WHERE real_path = ?", (real_path,)).fetchone()


def add_file(conn: sqlite3.Connection, conv_id: int, real_path: str, file_key: str, file_kind: str) -> int:
    conn.execute("INSERT OR IGNORE INTO files (conv_id, real_path, file_key, file_kind) VALUES (?, ?, ?, ?)",
                 (conv_id, real_path, file_key, file_kind))
    return conn.execute("SELECT file_id FROM files WHERE real_path = ?", (real_path,)).fetchone()[0]


def advance(conn: sqlite3.Connection, file_id: int, indexed_to: int, last_serial: Optional[str],
            inherited_start: int = 0, inherited_end: int = 0) -> None:
    conn.execute("UPDATE files SET indexed_to = ?1, last_serial = COALESCE(?2, last_serial), gone = 0, "
                 "inherited_start = CASE WHEN ?4 > inherited_end THEN ?3 ELSE inherited_start END, inherited_end = MAX(inherited_end, ?4) "
                 "WHERE file_id = ?5", (indexed_to, _safe(last_serial), inherited_start, inherited_end, file_id))


def drop_file_rows(conn: sqlite3.Connection, file_id: int) -> None:
    row = conn.execute("SELECT conv_id FROM files WHERE file_id = ?", (file_id,)).fetchone()
    keys = index_agent_ends.file_keys(conn, file_id)
    for table in ("turns", "threads", "markers", *index_calls.CALL_TABLES, *index_readers.READER_TABLES):
        conn.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))
    index_agent_ends.drop_file(conn, file_id)
    conn.execute("UPDATE files SET indexed_to = 0, last_serial = NULL, gone = 0, inherited_start = 0, inherited_end = 0 WHERE file_id = ?", (file_id,))
    if row:
        index_agent_ends.resolve(conn, row[0], keys)


def mark_gone(conn: sqlite3.Connection, file_id: int) -> None:
    conn.execute("UPDATE files SET gone = 1 WHERE file_id = ?", (file_id,))
    row = conn.execute("SELECT conv_id, indexed_to FROM files WHERE file_id = ?", (file_id,)).fetchone()
    conn.execute("INSERT OR REPLACE INTO markers (conv_id, file_id, off, kind, data) VALUES (?, ?, ?, ?, NULL)",
                 (row[0], file_id, row[1], MARKER_GONE))


def _safe(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return None
    return value if not isinstance(value, str) or is_ident(value) else None


def _json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _touch_turn(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> None:
    conn.execute("INSERT OR IGNORE INTO turns (conv_id, file_id, turn, start_off, end_off, opened_at, inherited) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (conv_id, file_id, event.turn, line_start, event.pos.offset, event.t, int(inherited)))
    conn.execute("UPDATE turns SET end_off = MAX(end_off, ?), bytes = MAX(end_off, ?) - start_off, inherited = inherited & ? "
                 "WHERE file_id = ? AND turn = ?", (event.pos.offset, event.pos.offset, int(inherited), file_id, event.turn))


def _count_tool(conn: sqlite3.Connection, file_id: int, turn: int, name: Optional[str]) -> None:
    row = conn.execute("SELECT top_tools FROM turns WHERE file_id = ? AND turn = ?", (file_id, turn)).fetchone()
    counts: Dict[str, int] = json.loads(row[0]) if row and row[0] else {}
    if is_ident(name) and (name in counts or len(counts) < TOOL_COUNTS_MAX):
        counts[name] = counts.get(name, 0) + 1
    conn.execute("UPDATE turns SET calls = calls + 1, top_tools = ? WHERE file_id = ? AND turn = ?",
                 (_json(counts), file_id, turn))


def _turn_event(conn: sqlite3.Connection, file_id: int, event: TimelineEvent, line_start: int) -> None:
    data, kind, turn = event.data, event.kind, event.turn
    if kind is Kind.PROMPT and event.pos.offset == turn:
        plain = data.get("plain")
        conn.execute("UPDATE turns SET origin = ?, plain = ? WHERE file_id = ? AND turn = ?",
                     (_safe(data.get("origin")), None if plain is None else int(bool(plain)), file_id, turn))
    elif kind is Kind.REPLY:
        index_readers.count_reply(conn, file_id, event, line_start)
    elif kind is Kind.TOOL_CALL:
        _count_tool(conn, file_id, turn, data.get("name"))
    elif kind is Kind.TURN_END:
        conn.execute("UPDATE turns SET ended_at = COALESCE(ended_at, ?), end_via = COALESCE(end_via, ?), end_kind = COALESCE(end_kind, ?), "
                     "ended_off = COALESCE(ended_off, ?) WHERE file_id = ? AND turn = ?",
                     (event.t, _safe(data.get("via")), _safe(data.get("end")), index_readers.first_end_off(event), file_id, turn))


def _launch(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> Set[str]:
    data = event.data
    if event.kind is Kind.SUBAGENT_START:
        kind, task = THREAD_AGENT, _safe(data.get("agent_id")) or _safe(data.get("tool_use_id"))
        agent = _safe(data.get("agent_id"))
    else:
        agent = None
        kind, task = data.get("bg_kind"), _safe(data.get("task_id")) or _safe(data.get("tool_use_id"))
        kind = kind if kind in THREAD_KINDS else THREAD_SHELL
    if not task:
        return set()
    tool_use = _safe(data.get("tool_use_id"))
    made = conn.execute("INSERT OR IGNORE INTO threads (conv_id, file_id, thread_kind, task_id, tool_use_id, start_off, status, agent_id, inherited, started_at, "
                        "launch_agent_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (conv_id, file_id, kind, task, tool_use, line_start, STATUS_RUNNING,
                                                                                    agent, int(inherited), event.t, agent))
    return {i for i in (task, tool_use, agent) if i} if made.rowcount and kind == THREAD_AGENT else set()


def _learn_agent_id(conn: sqlite3.Connection, file_id: int, event: TimelineEvent) -> Set[str]:
    data = event.data
    agent, call_id = _safe(data.get("task_id")), _safe(data.get("tool_use_id"))
    if not (agent and call_id and data.get("name") in AGENT_TOOLS):
        return set()
    learned = conn.execute("UPDATE threads SET launch_agent_id = ?1, agent_id = COALESCE(agent_id, ?1) WHERE file_id = ?2 AND thread_kind = ?3 "
                           "AND tool_use_id = ?4 AND launch_agent_id IS NULL", (agent, file_id, THREAD_AGENT, call_id)).rowcount
    return {agent, call_id} if learned else set()


def _target_thread(conn: sqlite3.Connection, file_id: int, event: TimelineEvent) -> Optional[int]:
    data = event.data
    for column, value in (("tool_use_id", data.get("tool_use_id")), ("task_id", data.get("task_id"))):
        if not is_ident(value):
            continue
        row = conn.execute(f"SELECT rowid FROM threads WHERE file_id = ? AND thread_kind != ? AND {column} = ? "
                           "ORDER BY (end_off IS NULL) DESC, start_off DESC LIMIT 1", (file_id, THREAD_AGENT, value)).fetchone()
        if row:
            return row[0]
    return None


def _land(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, inherited: bool = False) -> Set[str]:
    data = event.data
    status = data.get("status") or "done"
    status = status if status in THREAD_END_STATUSES else STATUS_OTHER
    if event.kind is Kind.SUBAGENT_END:
        scope = index_agent_ends.SCOPE_OWN if inherited else index_agent_ends.SCOPE_ANY
        return index_agent_ends.record_end(conn, conv_id, file_id, event, status, scope)
    target = _target_thread(conn, file_id, event)
    if target is not None:
        _close(conn, target, file_id, event, status)
        return set()
    if not inherited and index_agent_ends.can_end_agent(event):
        return index_agent_ends.record_end(conn, conv_id, file_id, event, status, index_agent_ends.SCOPE_OTHER)
    return set()


def _close(conn: sqlite3.Connection, target: int, end_file: int, event: TimelineEvent, status: str) -> None:
    if event.data.get("parked"):
        conn.execute("UPDATE threads SET parked = 1 WHERE end_off IS NULL AND rowid = ?", (target,))
        return
    conn.execute("UPDATE threads SET end_off = ?, end_file_id = ?, ended_at = ?, status = ?, parked = 0 WHERE rowid = ?",
                 (event.pos.offset, end_file, event.t, status, target))


def _marker(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent) -> None:
    kept = {key: _safe(value) for key, value in event.data.items() if _safe(value) is not None}
    conn.execute("INSERT OR REPLACE INTO markers (conv_id, file_id, off, kind, data) VALUES (?, ?, ?, ?, ?)",
                 (conv_id, file_id, event.pos.offset, MARKER_KINDS[event.kind], _json(kept) if kept else None))


def resolve_agents(conn: sqlite3.Connection, conv_id: int, touched: Set[str], file_id: Optional[int] = None) -> None:
    index_agent_ends.resolve(conn, conv_id, touched | (index_agent_copies.copy_keys(conn, conv_id, file_id) if file_id is not None else set()))


def apply_events(conn: sqlite3.Connection, conv_id: int, file_id: int, events: Iterable[TimelineEvent], line_start: int,
                 inherited: bool = False, touched: Optional[Set[str]] = None) -> None:
    mine: Set[str] = set()
    for event in events:
        if inherited and event.kind is Kind.CONVERSATION_SWITCH:
            event = event.model_copy(update={"turn": None})
        index_calls.apply_call_event(conn, conv_id, file_id, event, line_start, inherited)
        if event.turn is not None:
            _touch_turn(conn, conv_id, file_id, event, line_start, inherited)
            _turn_event(conn, file_id, event, line_start)
        index_readers.apply_reader_event(conn, conv_id, file_id, event, line_start, inherited)
        if event.kind in (Kind.SUBAGENT_START, Kind.BG_START):
            mine |= _launch(conn, conv_id, file_id, event, line_start, inherited)
        elif event.kind in (Kind.SUBAGENT_END, Kind.BG_END):
            mine |= _land(conn, conv_id, file_id, event, inherited)
        elif event.kind is Kind.TOOL_RESULT:
            mine |= _learn_agent_id(conn, file_id, event)
        elif event.kind is Kind.TOOL_CALL:
            mine |= index_agent_ends.record_send(conn, conv_id, file_id, event)
        elif event.kind in MARKER_KINDS and (not inherited or event.kind is Kind.CONVERSATION_SWITCH):
            _marker(conn, conv_id, file_id, event)
    if touched is None:
        resolve_agents(conn, conv_id, mine, file_id)
    else:
        touched |= mine
