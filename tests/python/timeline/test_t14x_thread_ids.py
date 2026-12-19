
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.pipeline import plugin_db
from src.core.timeline import index, index_read, plugin
from src.core.timeline.model import TimelineEvent
from tests.python.timeline.t14x_support import CONV, Script, notice

PARKED = "<note>This agent stopped with background work of its own still running.</note>"


class Rig:

    def __init__(self, state_dir: Path) -> None:
        self.dir, self.script = state_dir, Script()
        self.conn = plugin_db.open_db(state_dir, plugin.TIMELINE)
        self.conv_id = index.conv_id_of(self.conn, CONV, "claude")
        self.file_id = index.add_file(self.conn, self.conv_id, "/x/main.jsonl", "main", "conversation")

    def land(self, events: List[TimelineEvent], start: int) -> None:
        index.apply_events(self.conn, self.conv_id, self.file_id, events, start)
        self.conn.commit()

    def go(self, method: str, *args: Any, **kwargs: Any) -> List[TimelineEvent]:
        start = self.script.offset
        events = getattr(self.script, method)(*args, **kwargs)
        self.land(events, start)
        return events

    def launch(self, call_id: str = "toolu_b", agent: str = "a2") -> None:
        self.go("human")
        self.go("call", "Agent", call_id, subagent_type="general-purpose")
        self.go("result", call_id, f"Async agent launched successfully. agentId: {agent}",
                {"isAsync": True, "status": "async_launched", "agentId": agent})

    def agent(self) -> Dict[str, Any]:
        found = index_read.thread_rows(self.dir, CONV)
        assert found is not None
        return [t for t in found["threads"] if t["kind"] == "agent"][0]


def test_an_end_naming_only_the_agent_id_ends_the_thread(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launch()
    assert rig.agent()["status"] == "running"
    rig.go("queue", "enqueue", notice("a2"))
    row = rig.agent()
    assert row["status"] == "completed" and row["end_off"] is not None
    assert row["agent_id"] == "a2" and row["task_id"] == "toolu_b"


def test_a_synchronous_result_ends_and_names_the_agent(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human")
    rig.go("call", "Agent", "toolu_1", subagent_type="general-purpose")
    rig.go("result", "toolu_1", "agent output", {"agentId": "a1", "status": "completed"})
    row = rig.agent()
    assert row["status"] == "completed" and row["agent_id"] == "a1"


def test_a_parked_end_sets_the_flag_and_leaves_the_thread_running(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launch()
    rig.go("queue", "enqueue", notice("a2", extra=PARKED))
    row = rig.agent()
    assert row["status"] == "running" and row["end_off"] is None and row["parked"] is True


def test_a_real_end_clears_parked_and_a_parked_end_after_it_changes_nothing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launch()
    rig.go("queue", "enqueue", notice("a2", extra=PARKED))
    rig.go("queue", "enqueue", notice("a2"))
    row = rig.agent()
    assert row["status"] == "completed" and row["parked"] is False
    rig.go("queue", "enqueue", notice("a2", extra=PARKED))
    row = rig.agent()
    assert row["status"] == "completed" and row["parked"] is False and row["end_off"] is not None


def test_a_thread_that_never_parked_reads_not_parked(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launch()
    assert rig.agent()["parked"] is False
