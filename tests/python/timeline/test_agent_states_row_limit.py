
from __future__ import annotations

from pathlib import Path
from typing import List

from src.core.timeline import index_read
from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.t14x_support import CONV
from tests.python.timeline.test_resumed_agent_read_time import Rig, at

LIMIT = index_read.MAX_THREADS


def add_threads(rig: Rig, kind: str, starts: List[int], status: str = "running", prefix: str = "t") -> None:
    ended = None if status == "running" else 1
    rig.conn.executemany(
        "INSERT INTO threads (conv_id, file_id, thread_kind, task_id, tool_use_id, start_off, end_off, status, agent_id, parked, inherited, started_at) VALUES (?,?,?,?,?,?,?,?,?,0,0,?)",
        [(rig.conv_id, rig.main_id, kind, f"{prefix}{start}", f"toolu_{prefix}{start}", start, ended, status, f"{prefix}{start}" if kind == "agent" else None, "2026-01-01T00:00:00.000Z")
         for start in starts])
    rig.conn.commit()


def rows(rig: Rig, facts: AgentFacts | None) -> dict:
    return index_read.thread_rows(rig.dir, CONV, now=at(10), facts=facts)


def test_shells_do_not_cut_the_agents_when_facts_are_given(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    add_threads(rig, "agent", [10, 20], prefix="a")
    add_threads(rig, "shell", list(range(100, 700)), prefix="s")
    legacy = rows(rig, None)["threads"]
    assert len(legacy) == LIMIT and not [t for t in legacy if t["kind"] == "agent"]
    states = rows(rig, AgentFacts())
    assert {"a10", "a20"} <= {t["task_id"] for t in states["threads"] if t["kind"] == "agent"}
    assert states["agents_capped"] is False
    assert len([t for t in states["threads"] if t["kind"] == "shell"]) == LIMIT


def test_an_old_running_agent_is_never_cut_for_its_age(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    add_threads(rig, "agent", [5], prefix="r")
    add_threads(rig, "agent", list(range(100, 100 + LIMIT + 20)), status="completed", prefix="e")
    states = rows(rig, AgentFacts())
    agents = [t for t in states["threads"] if t["kind"] == "agent"]
    assert states["agents_capped"] is True and "r5" in {t["task_id"] for t in agents}
    assert len(agents) == LIMIT + 2
    assert [t["start_off"] for t in states["threads"]] == sorted((t["start_off"] for t in states["threads"]), reverse=True)


def test_without_facts_the_answer_has_no_new_key_and_the_old_cut(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    add_threads(rig, "agent", list(range(100, 100 + LIMIT + 20)), status="completed", prefix="e")
    legacy = rows(rig, None)
    assert set(legacy) == {"threads", "todo"} and len(legacy["threads"]) == LIMIT


def test_the_comparison_is_capped_only_by_the_agents_limit(tmp_path: Path) -> None:
    from src.core.timeline import shadow_subagents as sub
    from tests.python.timeline.reader_shadow_support import shadows as make_shadows
    from tests.python.timeline.test_shadow_round2 import _result, _row, _thread

    threads = [_thread("t1", "running", "a1", 1)] + [{**_thread(f"s{n}", "running", None, n), "kind": "shell"} for n in range(2, LIMIT + 100)]
    shadows = make_shadows(tmp_path)
    old = _result([_row("a1", "running", "no_end_recorded"), _row("a2", "running", "no_end_recorded")], 2)
    sub.compare(shadows, CONV, old, {"threads": threads, "todo": None, "agents_capped": False}, {})
    day = shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]
    assert "beyond_index_cap" not in day.get("excluded", {}) and day["classes"].get("real") == 1


def test_an_agent_file_with_no_launch_still_gets_its_row_in_a_capped_conversation(tmp_path: Path, monkeypatch) -> None:
    from src.core.timeline import index

    monkeypatch.setattr(index_read, "MAX_THREADS", 2)
    rig = Rig(tmp_path)
    rig.feed("main", 1, "human")
    rig.feed("agent", 4, "human")
    add_threads(rig, "agent", [100, 200, 300, 400], status="completed", prefix="a")
    owned = index.add_file(rig.conn, rig.conv_id, "/x/agent-a100.jsonl", "a100", "subagent")
    rig.agent_file = owned
    rig.feed("agent", 4, "human")
    states = rows(rig, AgentFacts())
    ids = [t["agent_id"] for t in states["threads"] if t["kind"] == "agent"]
    assert states["agents_capped"] is True
    assert "a5809e5310196a85a" in ids and ids.count("a100") == 0


def test_an_old_ended_agent_that_was_woken_is_never_cut(tmp_path: Path, monkeypatch) -> None:
    from src.core.timeline import index

    monkeypatch.setattr(index_read, "MAX_THREADS", 2)
    rig = Rig(tmp_path)
    rig.feed("main", 1, "human")
    add_threads(rig, "agent", [100, 200, 300, 400], status="completed", prefix="a")
    for agent, turn_at in (("b1", 500), ("b2", 8)):
        add_threads(rig, "agent", [5 if agent == "b1" else 6], status="completed", prefix=agent[0] + agent[1])
        rig.conn.execute("UPDATE threads SET agent_id = ?, ended_at = ? WHERE task_id = ?", (agent, "2026-01-01T00:00:10.000Z", f"{agent[0]}{agent[1]}{5 if agent == 'b1' else 6}"))
        rig.agent_file = index.add_file(rig.conn, rig.conv_id, f"/x/agent-{agent}.jsonl", agent, "subagent")
        rig.feed("agent", turn_at, "human")
        rig.feed("agent", turn_at + 1, "reply")
    rig.conn.commit()
    ids = {t["agent_id"] for t in index_read.thread_rows(rig.dir, CONV, now=at(520), facts=AgentFacts())["threads"] if t["kind"] == "agent"}
    assert "b1" in ids and "b2" not in ids
