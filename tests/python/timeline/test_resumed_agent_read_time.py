
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from src.core.pipeline import plugin_db
from src.core.subagents import activity_rule
from src.core.timeline import index, index_read, plugin
from tests.python.timeline.t14x_support import CONV, Script, notice

AGENT, CALL = "a5809e5310196a85a", "toolu_launch"
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return EPOCH + timedelta(seconds=seconds)


def stamped(seconds: float) -> str:
    return at(seconds).isoformat().replace("+00:00", "Z")


def write_agent_file(path: Path, *lines: tuple) -> None:
    import json

    envelope = {"agentId": AGENT, "isSidechain": True, "sessionId": CONV}
    path.write_text("\n".join(json.dumps({"type": kind, "timestamp": stamped(second), **envelope, **extra}) for kind, second, extra in lines) + "\n")


class Rig:

    def __init__(self, state_dir: Path, real: Optional[Path] = None) -> None:
        self.dir = state_dir
        self.conn = plugin_db.open_db(state_dir, plugin.TIMELINE)
        self.conv_id = index.conv_id_of(self.conn, CONV, "claude")
        self.main, self.agent = Script(), Script(file_key=AGENT, sidechain=True)
        self.main_id = index.add_file(self.conn, self.conv_id, "/x/main.jsonl", "main", "conversation")
        self.agent_file = index.add_file(self.conn, self.conv_id, str(real or f"/x/agent-{AGENT}.jsonl"), AGENT, "subagent")

    def feed(self, which: str, second: int, method: str, *args: Any, **kwargs: Any) -> None:
        script, file_id = (self.main, self.main_id) if which == "main" else (self.agent, self.agent_file)
        script.stamp = lambda _n: stamped(second)
        start = script.offset
        index.apply_events(self.conn, self.conv_id, file_id, getattr(script, method)(*args, **kwargs), start)
        self.conn.commit()

    def launched_and_ended(self, ended_at: int = 100) -> None:
        self.feed("main", 1, "human")
        self.feed("main", 2, "call", "Agent", CALL, subagent_type="general-purpose")
        self.feed("main", 3, "result", CALL, f"Async agent launched successfully. agentId: {AGENT}", {"isAsync": True, "status": "async_launched", "agentId": AGENT})
        self.feed("agent", 4, "human")
        self.feed("agent", ended_at - 1, "reply")
        self.feed("main", ended_at, "queue", "enqueue", notice(AGENT, tool_use=CALL))

    def row(self, now: datetime) -> Dict[str, Any]:
        found = index_read.thread_rows(self.dir, CONV, now=now)
        rows = [t for t in found["threads"] if t["kind"] == "agent"]
        assert len(rows) == 1
        return rows[0]


def test_an_agent_that_never_wrote_after_its_end_stays_ended(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    row = rig.row(at(150))
    assert row["status"] == "completed" and row["end_off"] is not None and "status_reason" not in row


def test_a_resume_with_an_open_turn_reads_running(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    row = rig.row(at(200))
    assert row["status"] == "running" and row["status_reason"] == "resumed_after_end"
    assert row["end_off"] is None and row["end_file_key"] is None and row["ended_at"] is None
    assert row["earlier_end"]["status"] == "completed"


def test_a_resume_that_already_answered_reads_running_while_recent(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    rig.feed("agent", 170, "reply")
    assert rig.row(at(175))["status"] == "running"


def test_activity_inside_the_clock_skew_is_not_a_resume(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended(ended_at=100)
    rig.feed("agent", 101, "reply")
    assert rig.row(at(150))["status"] == "completed"


def test_a_resumed_agent_silent_for_over_thirty_minutes_reads_unknown_like_the_old_reader(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    rig.feed("agent", 170, "reply")
    silent = rig.row(at(170) + activity_rule.SILENT_AFTER + timedelta(seconds=1))
    assert silent["status"] == "unknown" and silent["status_reason"] == "silent" and silent["earlier_end"]["status"] == "completed"
    assert rig.row(at(170) + activity_rule.SILENT_AFTER - timedelta(seconds=1))["status"] == "running"


def test_the_agent_ending_again_returns_to_its_end_state(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    rig.feed("agent", 170, "reply")
    rig.feed("main", 171, "call", "SendMessage", "toolu_send", to=AGENT, message="m")
    rig.feed("main", 172, "queue", "enqueue", notice(AGENT, tool_use="toolu_send"))
    row = rig.row(at(175))
    assert row["status"] == "completed" and row["ended_at"] is not None and row["end_off"] is not None


def test_an_open_turn_is_judged_by_the_file_tail_not_by_when_it_opened(tmp_path: Path) -> None:
    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 2000, {}), ("attachment", 9000, {}), ("user", 9100, {"isMeta": True}))
    rig = Rig(tmp_path / "db", real)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    assert rig.row(at(2100))["status"] == "running"
    assert rig.row(at(2000) + activity_rule.SILENT_AFTER + timedelta(seconds=5))["status"] == "unknown"


def test_a_message_waiting_when_the_agent_finished_opens_its_turn_inside_the_skew_and_it_still_works(tmp_path: Path) -> None:
    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 99, {}), ("user", 100.02, {}), ("assistant", 130, {}))
    rig = Rig(tmp_path / "db", real)
    rig.launched_and_ended(ended_at=100)
    rig.feed("agent", 100.02, "human", "queued message")
    row = rig.row(at(140))
    assert row["status"] == "running" and row["status_reason"] == "resumed_after_end"


def test_an_unanswered_task_notice_that_opened_a_turn_does_not_reopen_a_finished_agent(tmp_path: Path) -> None:
    real = tmp_path / "agent.jsonl"
    write_agent_file(real, ("assistant", 99, {}), ("user", 500, {"isMeta": True}))
    rig = Rig(tmp_path / "db", real)
    rig.launched_and_ended(ended_at=100)
    rig.feed("agent", 500, "human", "a notice the agent never answered")
    assert rig.row(at(520))["status"] == "completed"


def test_an_unreadable_file_falls_back_to_the_turn_times(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    assert rig.row(at(200))["status"] == "running"


def test_a_resumed_agent_that_then_parked_reads_as_the_old_reader_does_its_recorded_state(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    rig.feed("agent", 170, "reply")
    rig.feed("main", 171, "queue", "enqueue", notice(AGENT, extra="<note>This agent stopped with background work of its own still running.</note>"))
    row = rig.row(at(170) + activity_rule.SILENT_AFTER * 3)
    assert row["status"] == "running" and row["parked"] is True


def test_only_an_open_newest_turn_reads_a_file_and_the_read_is_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.subagents import files

    reads = []
    real_read = files._read_line_facts_uncached
    monkeypatch.setattr(files, "_read_line_facts_uncached", lambda *a, **k: (reads.append(1), real_read(*a, **k))[1])
    files.reset_caches_for_tests()
    path = tmp_path / "agent.jsonl"
    write_agent_file(path, ("assistant", 99, {}), ("assistant", 170, {}))
    rig = Rig(tmp_path / "db", path)
    rig.launched_and_ended()
    assert rig.row(at(150))["status"] == "completed" and reads == []
    rig.feed("agent", 160, "human", "keep going")
    rig.feed("agent", 170, "reply")
    assert rig.row(at(175))["status"] == "running" and reads == []
    rig.feed("agent", 180, "human", "again")
    assert rig.row(at(185))["status"] == "running" and len(reads) == 1
    assert rig.row(at(186))["status"] == "running" and len(reads) == 1


def test_a_task_resume_keeps_the_older_launch_row_ended(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("main", 120, "call", "Agent", "toolu_r2", subagent_type="general-purpose")
    rig.feed("main", 121, "result", "toolu_r2", f"Async agent launched successfully. agentId: {AGENT}", {"isAsync": True, "status": "async_launched", "agentId": AGENT})
    rig.feed("agent", 160, "human", "keep going")
    found = index_read.thread_rows(tmp_path, CONV, now=at(200))
    by_call = {t["tool_use_id"]: t["status"] for t in found["threads"]}
    assert by_call == {CALL: "completed", "toolu_r2": "running"}


def test_the_shadow_answer_counts_a_resumed_agent_as_open(tmp_path: Path) -> None:
    from src.core.timeline import shadow_subagents

    rig = Rig(tmp_path)
    rig.launched_and_ended()
    rig.feed("agent", 160, "human", "keep going")
    found = index_read.thread_rows(tmp_path, CONV, now=at(200))
    assert shadow_subagents.timeline_answer(found)["agents"][CALL]["end"] == "open"
    silent = index_read.thread_rows(tmp_path, CONV, now=at(200) + activity_rule.SILENT_AFTER * 2)
    assert shadow_subagents.timeline_answer(silent)["agents"][CALL]["end"] == "unknown:silent"
