
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Dict, List

from src.core.pipeline import contract as C
from src.core.pipeline import plugin_db
from src.core.timeline import index, index_read, plugin
from src.core.timeline.model import Kind, Pos, TimelineEvent
from tests.python.timeline.t14x_support import CONV, notice
from tests.python.timeline.test_t14x_thread_ids import Rig


def _event(kind: Kind, offset: int, **data: Any) -> TimelineEvent:
    return TimelineEvent(pos=Pos(conv=CONV, offset=offset, serial="s1"), kind=kind, data=data)


def _threads(rig: Rig) -> List[Dict[str, Any]]:
    found = index_read.thread_rows(rig.dir, CONV)
    assert found is not None
    return sorted(found["threads"], key=lambda t: t["start_off"])


def test_a_background_end_never_closes_an_agent_thread(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launch("toolu_b", "a2")
    rig.land([_event(Kind.BG_END, 9000, task_id="sh1", tool_use_id="toolu_b", status="completed", bg_kind="shell")], 8000)
    row = _threads(rig)[0]
    assert row["kind"] == "agent" and row["status"] == "running" and row["end_off"] is None


def test_an_agent_end_never_closes_a_shell_thread(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.land([_event(Kind.BG_START, 100, task_id="x1", tool_use_id="toolu_s", bg_kind="shell")], 50)
    rig.land([_event(Kind.SUBAGENT_END, 200, agent_id="x1", status="completed")], 150)
    shell = [t for t in _threads(rig) if t["kind"] == "shell"][0]
    assert shell["status"] == "running" and shell["end_off"] is None


def test_a_resumed_agent_end_closes_only_the_newest_open_launch(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launch("toolu_a", "a2")
    rig.go("queue", "enqueue", notice("a2"))
    first = _threads(rig)[0]
    assert first["status"] == "completed"
    rig.go("call", "Task", "toolu_c", resume="a2")
    rig.go("result", "toolu_c", "Async agent launched successfully. agentId: a2",
           {"isAsync": True, "status": "async_launched", "agentId": "a2"})
    rows = _threads(rig)
    assert [r["status"] for r in rows] == ["completed", "running"] and rows[0]["agent_id"] == rows[1]["agent_id"] == "a2"
    rig.go("queue", "enqueue", notice("a2", "failed"))
    rows = _threads(rig)
    assert [r["status"] for r in rows] == ["completed", "failed"]
    assert rows[0]["end_off"] == first["end_off"]


def test_a_second_end_of_the_same_launch_still_overwrites_its_own_end(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launch("toolu_a", "a2")
    rig.go("queue", "enqueue", notice("a2", "completed"))
    first = _threads(rig)[0]["end_off"]
    rig.go("queue", "enqueue", notice("a2", "killed"))
    row = _threads(rig)[0]
    assert row["status"] == "killed" and row["end_off"] > first


def test_thread_rows_are_the_newest_threads_first(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(index_read, "MAX_THREADS", 3)
    rig = Rig(tmp_path)
    for n in range(5):
        rig.land([_event(Kind.SUBAGENT_START, 100 * (n + 1), tool_use_id=f"toolu_{n}")], 100 * n + 1)
    got = index_read.thread_rows(tmp_path, CONV)
    assert got is not None
    assert [t["tool_use_id"] for t in got["threads"]] == ["toolu_4", "toolu_3", "toolu_2"]


def test_a_schema_2_file_without_the_thread_columns_starts_over(tmp_path: Path) -> None:
    db = tmp_path / "timeline.db"
    early = dataclasses.replace(plugin.TIMELINE, schema_version=2)
    conn = plugin_db.open_db(tmp_path, early, path=db)
    for table in ("threads",):
        conn.execute(f"DROP TABLE {table}")
    conn.execute("CREATE TABLE threads (conv_id INTEGER NOT NULL, file_id INTEGER NOT NULL, thread_kind TEXT NOT NULL, "
                 "task_id TEXT NOT NULL, tool_use_id TEXT, start_off INTEGER NOT NULL, end_off INTEGER, status TEXT NOT NULL, "
                 "PRIMARY KEY (file_id, thread_kind, task_id))")
    conn.commit()
    conn.close()
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    try:
        assert plugin_db.meta(conn, C.META_SCHEMA_VERSION) in ("9", 9)
        columns = [r[1] for r in conn.execute("PRAGMA table_info(threads)")]
        assert "agent_id" in columns and "parked" in columns
    finally:
        conn.close()


def test_the_unused_agent_lookup_is_gone() -> None:
    assert not hasattr(index_read, "thread_by_agent")


def test_file_progress_names_the_main_file_and_every_agent_file(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    agent_file = index.add_file(rig.conn, rig.conv_id, "/x/subagents/agent-a2.jsonl", "a2", "subagent")
    index.advance(rig.conn, rig.file_id, 400, None)
    index.advance(rig.conn, agent_file, 30, None)
    rig.conn.commit()
    assert index_read.file_progress(tmp_path, CONV) == {"main": 400, "a2": 30}
    assert index_read.file_progress(tmp_path, "not-indexed") is None
    assert index_read.file_progress(tmp_path / "absent", CONV) is None
