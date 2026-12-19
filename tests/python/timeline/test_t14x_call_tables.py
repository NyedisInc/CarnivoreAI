
from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.pipeline import plugin_db
from src.core.timeline import identifiers, index, index_read, plugin
from src.core.timeline.context import ToolRef
from tests.python.timeline.t14x_support import CONV
from tests.python.timeline.test_cold_index import _appended, _record, _write
from tests.python.timeline.test_t14x_thread_ids import Rig

TEXT = ("SUBJECTWORDS", "ACTIVEFORMWORDS", "PROMPTWORDS", "REASONWORDS", "0 9 * * 1")


def _ask(name: str, rig: Rig, *args: Any) -> Optional[List[Dict[str, Any]]]:
    query = getattr(index_read, name, None)
    return query(rig.dir, CONV, *args) if query else None


def _dump(rig: Rig) -> str:
    parts: List[str] = []
    for table in ("todo_calls", "harness_prompts", "timer_calls"):
        try:
            parts += [str(value) for row in rig.conn.execute(f"SELECT * FROM {table}") for value in row]
        except sqlite3.OperationalError:
            parts.append("no such table")
    return "|".join(parts)



def test_a_todowrite_is_one_whole_list_row_with_its_statuses_by_position(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "TodoWrite", "t1", todos=[{"content": "SUBJECTWORDS a", "activeForm": "ACTIVEFORMWORDS", "status": "pending"},
                                            {"content": "b", "status": "in_progress"}, {"content": "c", "status": "weird"}])
    rows = _ask("todo_calls", rig)
    assert rows is not None and len(rows) == 1
    assert (rows[0]["tool"], rows[0]["whole"], rows[0]["items"], rows[0]["task_id"], rows[0]["status"]) == ("TodoWrite", True, 3, None, None)
    assert rows[0]["statuses"] == ["pending", "in_progress", "weird"]


def test_a_taskcreate_row_gets_its_id_from_the_result_and_is_told_from_one_in_flight(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "TaskCreate", "t1", subject="SUBJECTWORDS", activeForm="ACTIVEFORMWORDS")
    rows = _ask("todo_calls", rig)
    assert rows is not None and [(r["tool"], r["task_id"], r["status"], r["whole"]) for r in rows] == [("TaskCreate", None, None, False)]
    rig.go("result", "t1", "Task #7 created successfully", {"task": {"id": "7", "subject": "SUBJECTWORDS"}})
    rows = _ask("todo_calls", rig)
    assert rows is not None and [(r["tool"], r["task_id"], r["status"], r["items"]) for r in rows] == [("TaskCreate", "7", "pending", 1)]


def test_a_taskupdate_row_names_its_task_and_the_status_it_set(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "TaskUpdate", "t1", taskId="7", status="completed")
    rig.go("call", "TaskUpdate", "t2", taskId="7", subject="SUBJECTWORDS renamed")
    rows = _ask("todo_calls", rig)
    assert rows is not None and [(r["tool"], r["task_id"], r["status"]) for r in rows] == [("TaskUpdate", "7", None), ("TaskUpdate", "7", "completed")]


def test_a_created_result_with_no_call_row_still_keeps_the_task(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.script.ctx.tools["toolu_inh"] = ToolRef("TaskCreate", None)
    rig.go("result", "toolu_inh", "Task #4 created", {"task": {"id": "4"}})
    rows = _ask("todo_calls", rig)
    assert rows is not None and [(r["tool"], r["task_id"], r["status"]) for r in rows] == [("TaskCreate", "4", "pending")]


def test_todo_rows_come_newest_first_and_are_bounded(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    for number in range(5):
        rig.go("call", "TaskUpdate", f"t{number}", taskId=str(number), status="completed")
    rows = _ask("todo_calls", rig, 3)
    assert rows is not None and [r["task_id"] for r in rows] == ["4", "3", "2"]
    assert all(rows[i]["off"] > rows[i + 1]["off"] for i in range(2))
    assert _ask("todo_calls", rig, 0) is not None and len(_ask("todo_calls", rig, 0) or []) == 1


def test_the_call_tables_hold_no_text(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "TodoWrite", "t1", todos=[{"content": "SUBJECTWORDS", "activeForm": "ACTIVEFORMWORDS", "status": "pending"}])
    rig.go("call", "TaskCreate", "t2", subject="SUBJECTWORDS", activeForm="ACTIVEFORMWORDS")
    rig.go("result", "t2", "Task #2 created: SUBJECTWORDS", {"task": {"id": "2", "subject": "SUBJECTWORDS"}})
    rig.go("call", "ScheduleWakeup", "w1", delaySeconds=60, prompt="PROMPTWORDS", reason="REASONWORDS")
    rig.go("result", "w1", "scheduled PROMPTWORDS", {"scheduledFor": 1})
    rig.go("call", "CronCreate", "c1", cron="0 9 * * 1", prompt="PROMPTWORDS")
    rig.go("user", "PROMPTWORDS fired", isMeta=True)
    dump = _dump(rig)
    assert "no such table" not in dump, "the three tables exist"
    assert not [word for word in TEXT if word in dump]
    assert len(_ask("todo_calls", rig) or []) == 2 and len(_ask("timer_calls", rig) or []) == 2 and len(_ask("harness_prompts", rig) or []) == 1


def test_a_sidechain_record_in_a_main_file_writes_no_call_row(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.script.side = True
    rig.go("call", "TodoWrite", "t1", todos=[{"content": "a", "status": "pending"}])
    rig.go("call", "ScheduleWakeup", "w1", delaySeconds=5)
    rig.go("user", "free text", isMeta=True)
    rig.script.side = False
    rig.go("call", "TaskUpdate", "t2", taskId="1", status="completed")
    assert [r["tool"] for r in _ask("todo_calls", rig) or []] == ["TaskUpdate"]
    assert _ask("timer_calls", rig) == [] and _ask("harness_prompts", rig) == []



def test_a_bare_ismeta_record_is_one_harness_prompt_row_with_its_shape(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "typed words")
    rig.go("user", "Base directory for this skill: /x\nSKILLBODY", isMeta=True)
    rig.go("user", "free text the harness injected", isMeta=True)
    rig.go("user", "<system-reminder>r</system-reminder>", isMeta=True)
    rows = _ask("harness_prompts", rig)
    assert rows is not None and [r["shape"] for r in rows] == ["reminder", "other", "skill_body"]
    assert all(r["t"] and r["off"] for r in rows)
    assert "SKILLBODY" not in _dump(rig) and "typed words" not in _dump(rig)



def test_a_timer_call_records_its_tool_its_id_and_whether_its_result_succeeded(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "ScheduleWakeup", "w1", delaySeconds=60, prompt="PROMPTWORDS", reason="REASONWORDS")
    rig.go("result", "w1", "ok", {"scheduledFor": 5})
    rig.go("call", "CronCreate", "c1", cron="0 9 * * 1", prompt="PROMPTWORDS")
    rig.go("user", [{"type": "tool_result", "tool_use_id": "c1", "content": "refused", "is_error": True}], toolUseResult="refused")
    rig.go("call", "CronDelete", "d1", id="abc12345")
    rig.go("call", "Bash", "b1", command="ls")
    rows = _ask("timer_calls", rig)
    assert rows is not None
    assert [(r["tool"], r["tool_use_id"], r["ok"]) for r in rows] == [("CronDelete", "d1", None), ("CronCreate", "c1", False),
                                                                      ("ScheduleWakeup", "w1", True)]


def test_a_second_result_never_overwrites_the_first_and_another_tools_result_never_lands(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "ScheduleWakeup", "w1", delaySeconds=60)
    rig.go("result", "w1", "ok", {"scheduledFor": 5})
    rig.go("user", [{"type": "tool_result", "tool_use_id": "w1", "content": "late", "is_error": True}])
    rows = _ask("timer_calls", rig)
    assert rows is not None and [r["ok"] for r in rows] == [True]


def test_the_timer_tool_names_equal_the_legacy_readers() -> None:
    from src.core.timers.contract import TIMER_TOOLS as LEGACY  # noqa: PLC0415

    assert tuple(getattr(identifiers, "TIMER_TOOLS", ())) == tuple(LEGACY)



def test_a_file_reset_clears_the_call_rows(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "TaskUpdate", "t1", taskId="1", status="completed")
    rig.go("call", "ScheduleWakeup", "w1", delaySeconds=1)
    index.drop_file_rows(rig.conn, rig.file_id)
    rig.conn.commit()
    assert (_ask("todo_calls", rig), _ask("timer_calls", rig)) == ([], [])


def test_a_v2_index_drops_the_call_rows_and_a_replay_rebuilds_them(tmp_path: Path) -> None:
    db = tmp_path / "timeline.db"
    v2 = dataclasses.replace(plugin.TIMELINE, schema_version=2)
    seed = plugin_db.open_db(tmp_path, v2, path=db)
    seed.execute("INSERT INTO convs (conv, family) VALUES ('stale', 'claude')")
    for table, values in (("todo_calls", "(1, 1, 5, 0, 't', 'TodoWrite', NULL, NULL, 9, 1, NULL)"),
                          ("harness_prompts", "(1, 1, 5, 't', 'other')"), ("timer_calls", "(1, 1, 5, 0, 't', 'CronCreate', 'x', NULL)")):
        try:
            seed.execute(f"INSERT INTO {table} VALUES {values}")
        except sqlite3.OperationalError:
            pass
    seed.commit()
    seed.close()
    transcript = tmp_path / f"{CONV}.jsonl"
    data = _write(transcript, [
        _record("user", 1, message={"role": "user", "content": "go"}, origin={"kind": "human"}, promptSource="typed"),
        _record("assistant", 2, message={"role": "assistant", "model": "m", "id": "m1", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "id": "w1", "name": "ScheduleWakeup", "input": {"delaySeconds": 5, "prompt": "PROMPTWORDS"}}]}),
    ])
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    try:
        plugin.TIMELINE.on_events(conn, (_appended(transcript, data),))
        conn.commit()
    finally:
        conn.close()
    check = sqlite3.connect(db)
    try:
        assert check.execute("SELECT tool, tool_use_id FROM timer_calls").fetchall() == [("ScheduleWakeup", "w1")]
        assert check.execute("SELECT COUNT(*) FROM todo_calls").fetchone()[0] == 0
        assert check.execute("SELECT COUNT(*) FROM harness_prompts").fetchone()[0] == 0
        assert check.execute("SELECT COUNT(*) FROM convs WHERE conv = 'stale'").fetchone()[0] == 0
    finally:
        check.close()
