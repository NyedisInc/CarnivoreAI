
from __future__ import annotations

import sqlite3
from typing import Any, Mapping, Optional, Tuple

from src.core.timeline.extract_todo import OP_CREATED, STATUS_NEW, TODO_TOOLS
from src.core.timeline.identifiers import TIMER_TOOLS
from src.core.timeline.model import THREAD_MAIN, Kind, TimelineEvent, is_ident

CALL_TABLES: Tuple[str, ...] = ("todo_calls", "harness_prompts", "timer_calls")
_OP_TOOL: Mapping[str, str] = {**{op: tool for tool, op in TODO_TOOLS.items()}, OP_CREATED: "TaskCreate"}

CALL_TABLE_SQL: Tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS todo_calls (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, "
    "n INTEGER NOT NULL, start_off INTEGER NOT NULL, t TEXT, tool TEXT NOT NULL, task_id TEXT, status TEXT, "
    "items INTEGER NOT NULL DEFAULT 0, whole INTEGER NOT NULL DEFAULT 0, statuses TEXT, res_start INTEGER, res_off INTEGER, "
    "inherited INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (file_id, off, n))",
    "CREATE TABLE IF NOT EXISTS harness_prompts (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, "
    "start_off INTEGER NOT NULL, t TEXT, shape TEXT, source TEXT, inherited INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (file_id, off))",
    "CREATE TABLE IF NOT EXISTS timer_calls (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, "
    "n INTEGER NOT NULL, start_off INTEGER NOT NULL, t TEXT, tool TEXT NOT NULL, tool_use_id TEXT, res_start INTEGER, res_off INTEGER, "
    "ok INTEGER, inherited INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (file_id, off, n))",
    "CREATE INDEX IF NOT EXISTS ix_timer_calls_call ON timer_calls (file_id, tool_use_id)",
)


def _word(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and is_ident(value) else None


def _call_key(event: TimelineEvent) -> Tuple[int, int]:
    parts = (event.parent or "").rsplit(":", 3)
    if len(parts) == 4 and parts[1].isdigit() and parts[2].isdigit():
        return int(parts[1]), int(parts[2])
    return event.pos.offset, event.n


def _statuses(value: Any) -> Optional[str]:
    words = [word for word in (_word(item) for item in value) if word] if isinstance(value, list) else []
    return ",".join(words) if words else None


def todo_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> None:
    data = event.data
    op = data.get("op")
    tool = _OP_TOOL.get(op)
    if tool is None:
        return
    off, n = _call_key(event)
    if op == OP_CREATED:
        done = conn.execute("UPDATE todo_calls SET task_id = ?, status = ? WHERE file_id = ? AND off = ? AND n = ? AND tool = ?",
                            (_word(data.get("task_id")), STATUS_NEW, file_id, off, n, tool)).rowcount
        if done:
            return
        off, n = event.pos.offset, event.n
    count = data.get("count")
    conn.execute("INSERT OR REPLACE INTO todo_calls (conv_id, file_id, off, n, start_off, t, tool, task_id, status, items, whole, statuses, inherited) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (conv_id, file_id, off, n, line_start, event.t, tool, _word(data.get("task_id")), _word(data.get("status")) if op != "write" else None,
                  count if isinstance(count, int) else 0, int(op == "write"), _statuses(data.get("statuses")), int(inherited)))


def todo_result_event(conn: sqlite3.Connection, file_id: int, event: TimelineEvent, line_start: int) -> None:
    if event.data.get("name") not in TODO_TOOLS or not event.parent:
        return
    off, n = _call_key(event)
    conn.execute("UPDATE todo_calls SET res_start = ?, res_off = ? WHERE file_id = ? AND off = ? AND n = ? AND res_off IS NULL",
                 (line_start, event.pos.offset, file_id, off, n))


def harness_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> None:
    conn.execute("INSERT OR REPLACE INTO harness_prompts (conv_id, file_id, off, start_off, t, shape, source, inherited) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (conv_id, file_id, event.pos.offset, line_start, event.t, _word(event.data.get("shape")), _word(event.data.get("source")),
                  int(inherited)))


def timer_call_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> None:
    name = event.data.get("name")
    if name in TIMER_TOOLS:
        conn.execute("INSERT OR IGNORE INTO timer_calls (conv_id, file_id, off, n, start_off, t, tool, tool_use_id, inherited) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (conv_id, file_id, event.pos.offset, event.n, line_start, event.t, name, _word(event.data.get("tool_use_id")), int(inherited)))


def timer_result_event(conn: sqlite3.Connection, file_id: int, event: TimelineEvent, line_start: int) -> None:
    data = event.data
    call_id = _word(data.get("tool_use_id"))
    if data.get("name") in TIMER_TOOLS and call_id and isinstance(data.get("ok"), bool):
        conn.execute("UPDATE timer_calls SET ok = ?, res_start = ?, res_off = ? WHERE file_id = ? AND tool_use_id = ? AND ok IS NULL",
                     (int(data["ok"]), line_start, event.pos.offset, file_id, call_id))


def apply_call_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool = False) -> None:
    if event.thread != THREAD_MAIN:
        return
    kind = event.kind
    if kind is Kind.TODO:
        todo_event(conn, conv_id, file_id, event, line_start, inherited)
    elif kind is Kind.HARNESS_PROMPT:
        harness_event(conn, conv_id, file_id, event, line_start, inherited)
    elif kind is Kind.TOOL_CALL:
        timer_call_event(conn, conv_id, file_id, event, line_start, inherited)
    elif kind is Kind.TOOL_RESULT:
        timer_result_event(conn, file_id, event, line_start)
        todo_result_event(conn, file_id, event, line_start)
