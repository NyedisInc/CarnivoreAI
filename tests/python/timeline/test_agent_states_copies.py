
from __future__ import annotations

import json
import os
from pathlib import Path

from src.core.subagents import files, workflow_ends
from src.core.timeline import index, index_read
from src.core.timeline.agent_facts import AgentFacts
from src.core.timeline import index_read
from tests.python.timeline.t14x_support import CONV
from tests.python.timeline.test_agent_states_unlaunched import agents
from tests.python.timeline.test_resumed_agent_read_time import AGENT, CALL, Rig, at, write_agent_file


def two_files_rig(tmp_path: Path, newer: str) -> Rig:
    flat = tmp_path / "subagents"
    run = flat / "workflows" / "wf_x"
    run.mkdir(parents=True)
    write_agent_file(flat / f"agent-{AGENT}.jsonl", ("assistant", 5, {}))
    write_agent_file(run / f"agent-{AGENT}.jsonl", ("assistant", 5, {}))
    (run / "journal.jsonl").write_text(json.dumps({"type": "result", "agentId": AGENT, "result": {}}) + "\n")
    for path, stamp in ((flat / f"agent-{AGENT}.jsonl", 2000 if newer == "flat" else 1000), (run / f"agent-{AGENT}.jsonl", 2000 if newer == "workflow" else 1000),
                        (run / "journal.jsonl", 6)):
        os.utime(path, (at(stamp).timestamp(), at(stamp).timestamp()))
    files.reset_caches_for_tests()
    workflow_ends.reset_journal_cache_for_tests()
    rig = Rig(tmp_path / "db", flat / f"agent-{AGENT}.jsonl")
    rig.feed("main", 1, "human")
    rig.feed("agent", 4, "human")
    rig.feed("agent", 5, "reply")
    second = index.add_file(rig.conn, rig.conv_id, str(run / f"agent-{AGENT}.jsonl"), AGENT, "subagent")
    rig.agent, rig.agent_file = rig.agent, second
    rig.feed("agent", 4, "human")
    rig.feed("agent", 5, "reply")
    return rig


def test_two_files_of_one_agent_id_make_one_row(tmp_path: Path) -> None:
    rows = agents(two_files_rig(tmp_path, "workflow"), at(3000), AgentFacts())
    assert len(rows) == 1 and rows[0]["status"] == "completed"


def test_the_newest_file_decides_which_copy_is_the_row(tmp_path: Path) -> None:
    rows = agents(two_files_rig(tmp_path, "flat"), at(5000), AgentFacts())
    assert len(rows) == 1 and rows[0]["status"] == "unknown" and rows[0]["status_reason"] == "silent"


def row_of(rig: Rig, now, facts):
    rows = [t for t in index_read.thread_rows(rig.dir, CONV, include_inherited=True, now=now, facts=facts)["threads"] if t["kind"] == "agent"]
    assert len(rows) == 1
    return rows[0]


def copied_in_rig(tmp_path: Path) -> Rig:
    rig = Rig(tmp_path)
    rig.feed("main", 1, "human")
    rig.feed("main", 2, "call", "Agent", CALL, subagent_type="general-purpose")
    rig.feed("main", 3, "result", CALL, f"Async agent launched successfully. agentId: {AGENT}", {"isAsync": True, "status": "async_launched", "agentId": AGENT})
    rig.conn.execute("UPDATE threads SET inherited = 1 WHERE conv_id = ?", (rig.conv_id,))
    rig.conn.execute("DELETE FROM files WHERE file_id = ?", (rig.agent_file,))
    rig.conn.commit()
    return rig


def test_a_copied_in_launch_with_no_file_here_is_unknown_not_running(tmp_path: Path) -> None:
    row = row_of(copied_in_rig(tmp_path), at(100), AgentFacts())
    assert row["status"] == "unknown" and row["status_reason"] == "agent_file_missing"


def test_without_facts_a_copied_in_launch_keeps_the_answer_consumers_read_today(tmp_path: Path) -> None:
    row = row_of(copied_in_rig(tmp_path), at(100), None)
    assert row["status"] == "running" and "status_reason" not in row


def test_a_launch_of_this_conversation_with_no_file_yet_stays_running(tmp_path: Path) -> None:
    rig = copied_in_rig(tmp_path)
    rig.conn.execute("UPDATE threads SET inherited = 0 WHERE conv_id = ?", (rig.conv_id,))
    rig.conn.commit()
    assert row_of(rig, at(100), AgentFacts())["status"] == "running"


def test_an_agent_with_two_files_is_at_rest_only_when_each_copy_is_indexed(tmp_path: Path) -> None:
    from src.core.timeline import shadow_subagents as sub

    parent = tmp_path / "p.jsonl"
    parent.write_bytes(b"x" * 10)
    snap = sub.Snapshot(10, (("a1", 100), ("a1", 5000)))
    one_number = {"main": 10, "a1": 5000}
    assert sub._at_rest(one_number, parent, snap, {"a1": [5000, 100]}) is None
    assert sub._at_rest(one_number, parent, snap, {"a1": [5000, 50]}) == sub.SKIP_BEHIND
    assert sub._at_rest(one_number, parent, snap, {"a1": [5000]}) == sub.SKIP_BEHIND
    assert sub._at_rest(one_number, parent, snap) is None


def test_file_copies_lists_every_file_of_an_agent_id_largest_first(tmp_path: Path) -> None:
    rig = two_files_rig(tmp_path, "workflow")
    rig.conn.execute("UPDATE files SET indexed_to = 100 WHERE file_id = ?", (rig.agent_file,))
    rig.conn.commit()
    copies = index_read.file_copies(rig.dir, CONV)
    assert copies is not None and sorted(copies[AGENT], reverse=True) == copies[AGENT] and len(copies[AGENT]) == 2
