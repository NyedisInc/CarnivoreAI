
from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pytest

from src.core.pipeline import contract as C
from src.core.pipeline import plugin_db
from src.core.timeline import index, index_read, plugin
from tests.python.timeline import head_support as H
from tests.python.timeline.t14x_support import CONV as SCRIPT_CONV
from tests.python.timeline.test_t14x_thread_ids import Rig

TABLES = ("turns", "threads", "todo_calls", "harness_prompts", "timer_calls", "prompts", "send_calls", "skill_fires")


def _has(conn: sqlite3.Connection, table: str, *columns: str) -> bool:
    names = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    return all(column in names for column in columns)


def _indexed(tmp_path: Path, fork: bool = False, cuts: Sequence[int] = ()) -> sqlite3.Connection:
    path = tmp_path / f"{H.CONV}.jsonl"
    data = H.head_and_own(fork).write(path)
    return H.index_file(tmp_path, path, data, cuts)


def _counts(conn: sqlite3.Connection, table: str) -> Dict[int, int]:
    if not _has(conn, table, "inherited"):
        return {0: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]}
    return dict(conn.execute(f"SELECT inherited, COUNT(*) FROM {table} GROUP BY inherited").fetchall())



def test_a_file_stamped_3_by_an_earlier_commit_starts_over(tmp_path: Path) -> None:
    db = tmp_path / "timeline.db"

    def old_three(conn: sqlite3.Connection, from_version: int) -> None:
        conn.execute("CREATE TABLE convs (conv_id INTEGER PRIMARY KEY, conv TEXT NOT NULL UNIQUE, family TEXT NOT NULL)")
        conn.execute("CREATE TABLE files (file_id INTEGER PRIMARY KEY, conv_id INTEGER NOT NULL, real_path TEXT NOT NULL UNIQUE, file_key TEXT NOT NULL, "
                     "file_kind TEXT NOT NULL, last_serial TEXT, indexed_to INTEGER NOT NULL DEFAULT 0, gone INTEGER NOT NULL DEFAULT 0)")
        conn.execute("CREATE TABLE todo_calls (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, off INTEGER NOT NULL, n INTEGER NOT NULL, "
                     "PRIMARY KEY (file_id, off, n))")

    seed = plugin_db.open_db(tmp_path, dataclasses.replace(plugin.TIMELINE, schema_version=3, migrate=old_three), path=db)
    seed.execute("INSERT INTO convs (conv, family) VALUES ('c1', 'claude')")
    seed.execute("INSERT INTO files (conv_id, real_path, file_key, file_kind, indexed_to) VALUES (1, '/x', 'main', 'conversation', 99)")
    seed.execute(f"INSERT INTO {C.CURSORS_TABLE} (path, conversation_id, family, file_kind, offset, lines, inherit_state, inherited_start, "
                 "inherited_end, updated_at) VALUES ('/x', 'c1', 'claude', 'conversation', 99, 1, 'none', 0, 0, 0)")
    seed.commit()
    seed.close()
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    try:
        assert plugin.TIMELINE.schema_version == index.SCHEMA_VERSION >= 4
        assert plugin_db.meta(conn, C.META_SCHEMA_VERSION) in (str(index.SCHEMA_VERSION), index.SCHEMA_VERSION)
        assert _has(conn, "files", "inherited_start", "inherited_end") and _has(conn, "todo_calls", "start_off", "res_off", "inherited")
        assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert conn.execute(f"SELECT COUNT(*) FROM {C.CURSORS_TABLE}").fetchone()[0] == 0
    finally:
        conn.close()



@pytest.mark.parametrize("fork", [False, True], ids=["resume-copy", "fork-copy"])
def test_the_copied_head_gets_rows_in_every_table_flagged_inherited(tmp_path: Path, fork: bool) -> None:
    conn = _indexed(tmp_path, fork)
    try:
        counts = {table: _counts(conn, table) for table in TABLES}
        assert counts["turns"] == {0: 1, 1: 1} and counts["threads"] == {1: 1}
        assert counts["todo_calls"] == {0: 1, 1: 1} and counts["timer_calls"] == {0: 1, 1: 1} and counts["prompts"] == {0: 1, 1: 1}
        assert counts["harness_prompts"] == {1: 1} and counts["send_calls"] == {1: 1} and counts["skill_fires"] == {1: 1}
        marks = conn.execute("SELECT kind FROM markers WHERE kind != 'todo'").fetchall()
        assert marks == ([("switch",)] if fork else [])
    finally:
        conn.close()


def test_files_store_the_inherited_range_the_pipeline_measured(tmp_path: Path) -> None:
    conn = _indexed(tmp_path)
    try:
        assert _has(conn, "files", "inherited_start", "inherited_end")
        start, end, done = conn.execute("SELECT inherited_start, inherited_end, indexed_to FROM files").fetchone()
        data = (tmp_path / f"{H.CONV}.jsonl").read_bytes()
        first_own = data.index(b'"sessionId": "' + H.CONV.encode())
        assert start == 0 and 0 < end <= first_own < done
        assert data[:end].count(b"\n") == 12 and done == len(data)
    finally:
        conn.close()


@pytest.mark.parametrize("cuts", [(1500,), (3000,), (1200, 2400, 3300)], ids=["mid-head", "late-head", "three-slices"])
def test_a_head_split_across_deliveries_is_flagged_the_same(tmp_path: Path, cuts: Sequence[int]) -> None:
    path = tmp_path / f"{H.CONV}.jsonl"
    data = H.head_and_own().write(path)
    ends = [i + 1 for i, byte in enumerate(data) if byte == 10]
    cut_at = [max(e for e in ends if e <= cut) for cut in cuts]
    whole = tmp_path / "whole"
    whole.mkdir()
    sliced = H.index_file(tmp_path, path, data, cut_at)
    one = H.index_file(whole, path, data)
    try:
        assert {t: _counts(sliced, t) for t in TABLES} == {t: _counts(one, t) for t in TABLES}
        assert sliced.execute("SELECT inherited_start, inherited_end FROM files").fetchall() == one.execute("SELECT inherited_start, inherited_end FROM files").fetchall()
        assert _counts(one, "todo_calls") == {0: 1, 1: 1}
    finally:
        sliced.close()
        one.close()


def test_the_exposure_reads_leave_the_head_out_and_include_inherited_brings_it_back(tmp_path: Path) -> None:
    conn = _indexed(tmp_path)
    conn.close()
    read = lambda name, *a, **k: getattr(index_read, name)(tmp_path, H.CONV, *a, **k)  # noqa: E731
    assert len(read("turns_before", None)) == 1 and len(read("turns_before", None, include_inherited=True)) == 2
    assert len(read("turn_rows", None, 20)) == 1 and len(read("turn_rows", None, 20, include_inherited=True)) == 2
    assert len(read("thread_rows")["threads"]) == 0 and len(read("thread_rows", include_inherited=True)["threads"]) == 1
    for name, own, whole in (("todo_calls", 1, 2), ("timer_calls", 1, 2), ("prompts", 1, 2), ("harness_prompts", 0, 1), ("send_calls", 0, 1),
                             ("skill_fires", 0, 1), ("prompt_turns", 1, 2)):
        assert (len(read(name)), len(read(name, include_inherited=True))) == (own, whole), name
    assert [row["inherited"] for row in read("todo_calls", include_inherited=True)] == [False, True]


def test_the_head_turn_keeps_its_own_reply_and_the_turn_the_head_began_is_shown_once_the_file_continues_it(tmp_path: Path) -> None:
    path = tmp_path / f"{H.CONV}.jsonl"
    doc = H.Doc()
    doc.human(H.PARENT)
    doc.call(H.PARENT, "Read", "tr1")
    doc.result(H.CONV, "tr1")
    doc.reply(H.CONV, msg="msg_cont")
    data = doc.write(path)
    conn = H.index_file(tmp_path, path, data)
    try:
        assert _counts(conn, "turns") == {0: 1}
        assert conn.execute("SELECT calls, replies FROM turns").fetchone() == (1, 1)
    finally:
        conn.close()



def _span(rig: Rig, method: str, *args: Any, **kwargs: Any) -> tuple:
    start = rig.script.offset
    rig.go(method, *args, **kwargs)
    return start, rig.script.offset


def test_call_tables_carry_the_call_line_start_and_the_result_span(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    wake = _span(rig, "call", "ScheduleWakeup", "tw1", delaySeconds=60)
    wake_res = _span(rig, "result", "tw1")
    write = _span(rig, "call", "TodoWrite", "tw2", todos=[{"status": "pending"}])
    write_res = _span(rig, "result", "tw2")
    create = _span(rig, "call", "TaskCreate", "tc1", subject="s")
    create_res = _span(rig, "result", "tc1", "Task #5 created", {"task": {"id": "5"}})
    update = _span(rig, "call", "TaskUpdate", "tu1", taskId="5", status="completed")
    assert _has(rig.conn, "timer_calls", "start_off", "res_start", "res_off") and _has(rig.conn, "todo_calls", "start_off", "res_start", "res_off")
    timers = index_read.timer_calls(rig.dir, SCRIPT_CONV)
    assert timers is not None and [(r["start_off"], r["off"], r["res_start"], r["res_off"], r["ok"]) for r in timers] == \
        [(wake[0], wake[1], wake_res[0], wake_res[1], True)]
    todos = index_read.todo_calls(rig.dir, SCRIPT_CONV)
    assert todos is not None
    got = {r["tool"]: (r["start_off"], r["off"], r["res_start"], r["res_off"]) for r in todos}
    assert got == {"TodoWrite": (write[0], write[1], write_res[0], write_res[1]), "TaskCreate": (create[0], create[1], create_res[0], create_res[1]),
                   "TaskUpdate": (update[0], update[1], None, None)}
    assert [r["task_id"] for r in todos if r["tool"] == "TaskCreate"] == ["5"]


def test_a_harness_prompt_keeps_its_line_start_and_prompt_source(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    span = _span(rig, "user", "fired words", isMeta=True, promptSource="scheduled")
    rows = index_read.harness_prompts(rig.dir, SCRIPT_CONV)
    assert _has(rig.conn, "harness_prompts", "source", "start_off")
    assert rows is not None and [(r["start_off"], r["off"], r["source"]) for r in rows] == [(span[0], span[1], "scheduled")]



def test_a_turn_with_no_reply_says_so_and_a_reply_whose_id_is_text_is_still_an_answer(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "Read", "t1")
    rows = index_read.prompt_turns(rig.dir, SCRIPT_CONV)
    assert rows is not None and (rows[0]["reply_msg"], rows[0]["reply_off"], rows[0]["reply_final"]) == (None, None, None)
    rig.go("human")
    rig.go("feed", {"type": "assistant", "message": {"role": "assistant", "model": "m", "id": "two words id", "stop_reason": "end_turn",
                                                       "content": [{"type": "text", "text": "fixture reply"}]}})
    newest = index_read.prompt_turns(rig.dir, SCRIPT_CONV)[0]
    assert _has(rig.conn, "turns", "reply_anon")
    assert newest["reply_msg"] is None and newest["reply_off"] is not None
    assert (newest["reply_final"], newest["reply_anon"]) == (True, True)


def test_the_end_columns_all_describe_the_first_end_of_the_turn(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    first = _span(rig, "reply")
    rig.go("feed", {"type": "system", "subtype": "turn_duration", "durationMs": 5})
    row = rig.conn.execute("SELECT ended_at, end_via, ended_off FROM turns").fetchone()
    assert row[1] == "stop_reason" and row[2] == first[1]
    assert row[0] == "2026-01-01T00:00:02.000Z"



def test_a_sub_agents_own_file_writes_no_call_rows(tmp_path: Path) -> None:
    from tests.python.timeline.t14x_support import Script

    rig = Rig(tmp_path)
    rig.script = Script(file_key="a1b2c3")
    rig.go("human")
    rig.go("call", "TodoWrite", "t1", todos=[{"status": "pending"}])
    rig.go("call", "ScheduleWakeup", "t2", delaySeconds=5)
    rig.go("user", "fired words", isMeta=True, promptSource="scheduled")
    assert [rig.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("todo_calls", "timer_calls", "harness_prompts")] == [0, 0, 0]
