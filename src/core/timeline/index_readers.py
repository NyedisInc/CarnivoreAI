
from __future__ import annotations

import sqlite3
from typing import Optional, Tuple

from src.core.timeline.model import THREAD_MAIN, THREAD_SIDE, Kind, TimelineEvent, is_ident

READER_TABLES: Tuple[str, ...] = ("prompts", "send_calls", "skill_fires")
SOURCE_TOOL_USE, SOURCE_SLASH = "tool_use", "slash"
SEND_TOOL, SKILL_TOOL = "SendMessage", "Skill"
SEND_ROW_THREADS = frozenset({THREAD_MAIN, THREAD_SIDE})
PART_INVOCATION = "invocation"

TURN_COLUMNS = ("ended_off INTEGER, reply_msg TEXT, reply_start INTEGER, reply_off INTEGER, reply_final INTEGER, "
                "reply_anon INTEGER NOT NULL DEFAULT 0")

READER_TABLE_SQL: Tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS prompts (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, n INTEGER NOT NULL, "
    "start_off INTEGER NOT NULL, t TEXT, turn INTEGER, origin TEXT, origin_source TEXT, typed INTEGER NOT NULL DEFAULT 0, "
    "chars INTEGER NOT NULL DEFAULT 0, side INTEGER NOT NULL DEFAULT 0, inherited INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (file_id, off, n))",
    "CREATE INDEX IF NOT EXISTS ix_prompts_origin ON prompts (file_id, origin, off)",
    "CREATE TABLE IF NOT EXISTS send_calls (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, n INTEGER NOT NULL, "
    "start_off INTEGER NOT NULL, t TEXT, tool_use_id TEXT, res_off INTEGER, res_start INTEGER, ok INTEGER, success INTEGER, "
    "side INTEGER NOT NULL DEFAULT 0, inherited INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (file_id, off, n))",
    "CREATE INDEX IF NOT EXISTS ix_send_calls_call ON send_calls (file_id, tool_use_id)",
    "CREATE INDEX IF NOT EXISTS ix_send_calls_conv_call ON send_calls (conv_id, tool_use_id)",
    "CREATE TABLE IF NOT EXISTS skill_fires (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, n INTEGER NOT NULL, "
    "start_off INTEGER NOT NULL, t TEXT, source TEXT NOT NULL, name TEXT NOT NULL, inherited INTEGER NOT NULL DEFAULT 0, "
    "PRIMARY KEY (file_id, off, n))",
)

_KINDS = frozenset({Kind.PROMPT, Kind.TOOL_CALL, Kind.TOOL_RESULT, Kind.COMMAND})


def _word(value: object) -> Optional[str]:
    return value if isinstance(value, str) and is_ident(value) else None


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def prompt_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> None:
    data = event.data
    conn.execute("INSERT OR REPLACE INTO prompts (conv_id, file_id, off, n, start_off, t, turn, origin, origin_source, typed, chars, side, inherited) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (conv_id, file_id, event.pos.offset, event.n, line_start, event.t, event.turn, _word(data.get("origin")),
                  _word(data.get("origin_source")), int(data.get("typed") is True), _count(data.get("chars")),
                  int(event.thread == THREAD_SIDE), int(inherited)))


def is_send_row(event: TimelineEvent) -> bool:
    return event.kind is Kind.TOOL_CALL and event.data.get("name") == SEND_TOOL and event.thread in SEND_ROW_THREADS


def send_call_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> None:
    conn.execute("INSERT OR IGNORE INTO send_calls (conv_id, file_id, off, n, start_off, t, tool_use_id, side, inherited) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (conv_id, file_id, event.pos.offset, event.n, line_start, event.t, _word(event.data.get("tool_use_id")),
                  int(event.thread == THREAD_SIDE), int(inherited)))


def send_result_event(conn: sqlite3.Connection, file_id: int, event: TimelineEvent, line_start: int) -> None:
    data = event.data
    call_id = _word(data.get("tool_use_id"))
    if not call_id:
        return
    success = data.get("success")
    conn.execute("UPDATE send_calls SET res_off = ?, res_start = ?, ok = ?, success = ? WHERE file_id = ? AND tool_use_id = ? AND res_off IS NULL",
                 (event.pos.offset, line_start, int(data.get("ok") is True), None if not isinstance(success, bool) else int(success), file_id, call_id))


def skill_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool) -> None:
    data = event.data
    if event.kind is Kind.TOOL_CALL:
        source, name = SOURCE_TOOL_USE, _word(data.get("skill")) if data.get("name") == SKILL_TOOL else None
    else:
        raw = _word(data.get("name")) if data.get("part") == PART_INVOCATION and data.get("via") == "user" else None
        source, name = SOURCE_SLASH, _word(raw[1:]) if raw and raw.startswith("/") else None
    if name:
        conn.execute("INSERT OR REPLACE INTO skill_fires (conv_id, file_id, off, n, start_off, t, source, name, inherited) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (conv_id, file_id, event.pos.offset, event.n, line_start, event.t, source, name, int(inherited)))


def count_reply(conn: sqlite3.Connection, file_id: int, event: TimelineEvent, line_start: int) -> None:
    if event.thread != THREAD_MAIN:
        conn.execute("UPDATE turns SET replies = replies + 1 WHERE file_id = ? AND turn = ?", (file_id, event.turn))
        return
    msg = _word(event.msg)
    conn.execute("UPDATE turns SET replies = replies + 1, "
                 "reply_start = CASE WHEN reply_final = 1 OR (reply_msg IS ?1 AND reply_start IS NOT NULL) THEN reply_start ELSE ?2 END, "
                 "reply_off = CASE WHEN reply_final = 1 THEN reply_off ELSE ?3 END, "
                 "reply_anon = CASE WHEN reply_final = 1 THEN reply_anon ELSE ?7 END, "
                 "reply_final = CASE WHEN reply_final = 1 THEN 1 ELSE ?4 END, "
                 "reply_msg = CASE WHEN reply_final = 1 THEN reply_msg ELSE ?1 END WHERE file_id = ?5 AND turn = ?6",
                 (msg, line_start, event.pos.offset, int(event.data.get("final") is True), file_id, event.turn,
                  int(event.data.get("msg_text") is True)))


def first_end_off(event: TimelineEvent) -> Optional[int]:
    return event.pos.offset if event.thread == THREAD_MAIN else None


def apply_reader_event(conn: sqlite3.Connection, conv_id: int, file_id: int, event: TimelineEvent, line_start: int, inherited: bool = False) -> None:
    kind = event.kind
    if kind not in _KINDS:
        return
    thread = event.thread
    if thread != THREAD_MAIN and not (thread == THREAD_SIDE and kind in (Kind.PROMPT, Kind.TOOL_CALL, Kind.TOOL_RESULT)):
        return
    if kind is Kind.PROMPT:
        prompt_event(conn, conv_id, file_id, event, line_start, inherited)
    elif kind is Kind.TOOL_CALL:
        if is_send_row(event):
            send_call_event(conn, conv_id, file_id, event, line_start, inherited)
        elif event.data.get("name") == SKILL_TOOL and thread == THREAD_MAIN:
            skill_event(conn, conv_id, file_id, event, line_start, inherited)
    elif kind is Kind.TOOL_RESULT:
        if event.data.get("name") == SEND_TOOL:
            send_result_event(conn, file_id, event, line_start)
    else:
        skill_event(conn, conv_id, file_id, event, line_start, inherited)
