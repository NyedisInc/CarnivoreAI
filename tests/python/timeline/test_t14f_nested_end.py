
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from src.core.pipeline import plugin_db
from src.core.timeline import index, index_read, plugin
from tests.python.timeline.t14x_support import CONV, Script, notice

SPAWNER, NESTED, CALL = "aspawner0000000001", "anested00000000002", "toolu_nested"


class TwoFiles:

    def __init__(self, state_dir: Path) -> None:
        self.dir = state_dir
        self.conn = plugin_db.open_db(state_dir, plugin.TIMELINE)
        self.conv_id = index.conv_id_of(self.conn, CONV, "claude")
        self.main = Script()
        self.agent = Script(file_key=SPAWNER, sidechain=True)
        self.main_id = index.add_file(self.conn, self.conv_id, "/x/main.jsonl", "main", "conversation")
        self.agent_id = index.add_file(self.conn, self.conv_id, f"/x/agent-{SPAWNER}.jsonl", SPAWNER, "subagent")

    def feed(self, which: str, method: str, *args: Any, **kwargs: Any) -> None:
        script = self.main if which == "main" else self.agent
        file_id = self.main_id if which == "main" else self.agent_id
        start = script.offset
        events = getattr(script, method)(*args, **kwargs)
        index.apply_events(self.conn, self.conv_id, file_id, events, start)
        self.conn.commit()

    def launch_in_agent_file(self, call_id: str = CALL, agent: str = NESTED, kind: str = "Agent") -> None:
        self.feed("agent", "human")
        self.feed("agent", "call", kind, call_id, subagent_type="general-purpose")
        self.feed("agent", "result", call_id, f"Async agent launched successfully. agentId: {agent}",
                  {"isAsync": True, "status": "async_launched", "agentId": agent})

    def thread(self, kind: str = "agent") -> Optional[Dict[str, Any]]:
        found = index_read.thread_rows(self.dir, CONV)
        rows = [t for t in (found or {"threads": []})["threads"] if t["kind"] == kind]
        return rows[0] if rows else None


@pytest.mark.parametrize("text", [notice(NESTED, tool_use=CALL), notice(NESTED)], ids=["with_tool_use_id", "agent_id_only"])
def test_a_main_file_notice_closes_an_agent_launched_in_an_agent_file(tmp_path: Path, text: str) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.launch_in_agent_file()
    rig.feed("main", "queue", "enqueue", text)
    row = rig.thread()
    assert row is not None and row["file_key"] == SPAWNER
    assert row["status"] == "completed" and row["end_off"] is not None and row["agent_id"] == NESTED


def test_the_notice_may_be_indexed_before_the_launch_it_ends(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(NESTED, tool_use=CALL))
    rig.launch_in_agent_file()
    row = rig.thread()
    assert row is not None and row["status"] == "completed" and row["end_off"] is not None


def test_a_shell_end_in_main_never_closes_an_agent_thread_in_another_file(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.launch_in_agent_file()
    rig.feed("main", "call", "Bash", "toolu_sh", run_in_background=True)
    rig.feed("main", "result", "toolu_sh", "Command running in background with ID: sh1", {"backgroundTaskId": "sh1"})
    rig.feed("main", "queue", "enqueue", notice("sh1", tool_use="toolu_sh"))
    rig.feed("main", "queue", "enqueue", notice("unrelated9"))
    row = rig.thread()
    assert row is not None and row["status"] == "running" and row["end_off"] is None
    shell = rig.thread("shell")
    assert shell is not None and shell["status"] == "completed"


def test_a_notice_of_a_known_shell_that_shares_no_id_with_the_agent_leaves_it_running(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "call", "Bash", "toolu_sh", run_in_background=True)
    rig.feed("main", "result", "toolu_sh", "Command running in background with ID: sh2", {"backgroundTaskId": "sh2"})
    rig.launch_in_agent_file()
    rig.feed("main", "queue", "enqueue", notice("sh2", tool_use="toolu_sh"))
    agent = rig.thread()
    assert agent is not None and agent["status"] == "running"


@pytest.mark.parametrize("stamped", [4, 5])
def test_a_file_stamped_below_6_starts_over_and_gains_the_agent_end_tables(tmp_path: Path, stamped: int) -> None:
    import dataclasses

    from src.core.pipeline import contract as C

    db = tmp_path / "timeline.db"
    seed = plugin_db.open_db(tmp_path, dataclasses.replace(plugin.TIMELINE, schema_version=stamped), path=db)
    seed.execute("INSERT INTO convs (conv, family) VALUES ('c1', 'claude')")
    seed.execute("INSERT INTO files (conv_id, real_path, file_key, file_kind, indexed_to) VALUES (1, '/x', 'main', 'conversation', 99)")
    seed.commit()
    seed.close()
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    try:
        assert index.SCHEMA_VERSION == 9 and plugin_db.meta(conn, C.META_SCHEMA_VERSION) in ("9", 9)
        assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM agent_ends").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM agent_sends").fetchone()[0] == 0
        assert conn.execute("SELECT started_at, ended_at FROM threads").fetchall() == []
    finally:
        conn.close()
