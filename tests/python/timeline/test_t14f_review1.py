
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Tuple

import pytest

from src.core.timeline import index
from src.core.timeline import shadow_subagents as sub
from src.core.timeline.reader_shadow import CLASS_REAL
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV
from tests.python.timeline.t14x_support import Script, notice
from tests.python.timeline.test_shadow_subagents import NESTED_ID, _day, _nested_case
from tests.python.timeline.test_t14f_nested_end import NESTED, SPAWNER, TwoFiles

X = "a1111111111111111"


def agents(rig: TwoFiles) -> List[Tuple[Any, ...]]:
    rows = rig.conn.execute("SELECT tool_use_id, status, end_off IS NOT NULL FROM threads WHERE thread_kind = 'agent' ORDER BY start_off, rowid").fetchall()
    return [tuple(r) for r in rows]


def replay_agent_file(rig: TwoFiles, *launches: Tuple[str, str]) -> None:
    index.drop_file_rows(rig.conn, rig.agent_id)
    rig.conn.commit()
    rig.agent = Script(file_key=SPAWNER, sidechain=True)
    for call_id, agent in launches:
        rig.launch_in_agent_file(call_id=call_id, agent=agent)



def test_120_nested_agents_with_paired_notices_all_close_on_a_replay(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    for i in range(120):
        for _ in range(2):
            rig.feed("main", "queue", "enqueue", notice(f"a{i:016x}", tool_use=f"toolu_{i:04d}"))
    for i in range(120):
        rig.launch_in_agent_file(call_id=f"toolu_{i:04d}", agent=f"a{i:016x}")
    rows = agents(rig)
    assert len(rows) == 120 and [r for r in rows if r[1] == "running"] == []



@pytest.mark.parametrize("end_first", [True, False], ids=["end_before_launch", "end_after_launch"])
def test_a_reset_of_the_agent_file_keeps_the_end_main_delivered_once(tmp_path: Path, end_first: bool) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    if end_first:
        rig.feed("main", "queue", "enqueue", notice(NESTED, tool_use="toolu_nested"))
        rig.launch_in_agent_file()
    else:
        rig.launch_in_agent_file()
        rig.feed("main", "queue", "enqueue", notice(NESTED, tool_use="toolu_nested"))
    assert agents(rig) == [("toolu_nested", "completed", True)]
    replay_agent_file(rig, ("toolu_nested", NESTED))
    assert agents(rig) == [("toolu_nested", "completed", True)]


def test_a_reset_of_main_reopens_what_its_ends_closed_and_the_replay_closes_it_again(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.launch_in_agent_file()
    rig.feed("main", "queue", "enqueue", notice(NESTED, tool_use="toolu_nested"))
    index.drop_file_rows(rig.conn, rig.main_id)
    rig.conn.commit()
    assert agents(rig) == [("toolu_nested", "running", False)]
    rig.main = Script()
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(NESTED, tool_use="toolu_nested"))
    assert agents(rig) == [("toolu_nested", "completed", True)]



def test_an_end_consumed_by_its_own_launch_never_closes_a_later_run_of_the_agent(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r1"))
    rig.feed("agent", "human")
    rig.feed("agent", "call", "Agent", "toolu_r1", subagent_type="general-purpose")
    rig.feed("agent", "result", "toolu_r1", "plain sync answer")
    rig.launch_in_agent_file(call_id="toolu_r2", agent=X)
    first, second = agents(rig)
    assert first[0] == "toolu_r1" and first[2] and second == ("toolu_r2", "running", False)



def _resume(rig: TwoFiles, live: bool) -> List[Tuple[Any, ...]]:
    rig.feed("main", "human")
    if live:
        rig.launch_in_agent_file(call_id="toolu_r1", agent=X)
        rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r1"))
        rig.launch_in_agent_file(call_id="toolu_r2", agent=X)
        rig.feed("main", "queue", "enqueue", notice(X, status="completed", tool_use="toolu_r2"))
    else:
        rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r1"))
        rig.feed("main", "queue", "enqueue", notice(X, status="completed", tool_use="toolu_r2"))
        rig.launch_in_agent_file(call_id="toolu_r1", agent=X)
        rig.launch_in_agent_file(call_id="toolu_r2", agent=X)
    return agents(rig)


def test_a_task_resume_replayed_with_main_first_answers_what_live_answered(tmp_path: Path) -> None:
    live = _resume(TwoFiles(tmp_path / "live"), True)
    replay = _resume(TwoFiles(tmp_path / "replay"), False)
    assert live == [("toolu_r1", "killed", True), ("toolu_r2", "completed", True)]
    assert replay == live



def test_a_thread_row_names_the_file_its_end_landed_in(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.launch_in_agent_file()
    rig.feed("main", "queue", "enqueue", notice(NESTED, tool_use="toolu_nested"))
    row = rig.thread()
    assert row is not None and row["file_key"] == SPAWNER and row.get("end_file_key") == "main"
    rig.feed("main", "call", "Bash", "toolu_sh", run_in_background=True)
    rig.feed("main", "result", "toolu_sh", "Command running in background with ID: sh1", {"backgroundTaskId": "sh1"})
    rig.feed("main", "queue", "enqueue", notice("sh1", tool_use="toolu_sh"))
    shell = rig.thread("shell")
    assert shell is not None and shell.get("end_file_key") == "main" and shell["file_key"] == "main"



def test_the_nested_class_does_not_excuse_an_end_that_came_from_another_file(tmp_path: Path) -> None:
    result, rows = _nested_case()
    rows["threads"][0]["end_file_key"] = "main"
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {NESTED_ID: "toolu_n"}, frozenset({NESTED_ID}))
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day.get("known", {}) == {}



def test_an_end_naming_only_the_agent_id_waits_for_the_result_that_names_it(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(NESTED))
    rig.feed("agent", "human")
    rig.feed("agent", "call", "Agent", "toolu_nested", subagent_type="general-purpose")
    assert agents(rig) == [("toolu_nested", "running", False)]
    rig.feed("agent", "result", "toolu_nested", f"Async agent launched successfully. agentId: {NESTED}",
             {"isAsync": True, "status": "async_launched", "agentId": NESTED})
    assert agents(rig) == [("toolu_nested", "completed", True)]


def test_a_parked_end_that_waits_marks_the_launch_parked_and_a_real_end_still_closes_it(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(NESTED, extra=support.PARKED_NOTE, tool_use="toolu_nested"))
    rig.launch_in_agent_file()
    row = rig.thread()
    assert row is not None and row["status"] == "running" and row["parked"] and row["end_off"] is None
    rig.feed("main", "queue", "enqueue", notice(NESTED, status="completed", tool_use="toolu_nested"))
    row = rig.thread()
    assert row is not None and row["status"] == "completed" and not row["parked"]



def test_an_end_from_the_inherited_head_never_closes_a_run_of_another_file(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    start = rig.main.offset
    events = rig.main.queue("enqueue", notice(NESTED, tool_use="toolu_nested"))
    index.apply_events(rig.conn, rig.conv_id, rig.main_id, events, start, True)
    rig.conn.commit()
    rig.launch_in_agent_file()
    assert agents(rig) == [("toolu_nested", "running", False)]


def test_a_file_that_is_gone_keeps_its_ends_so_a_later_launch_still_closes(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(NESTED, tool_use="toolu_nested"))
    index.mark_gone(rig.conn, rig.main_id)
    rig.launch_in_agent_file()
    assert agents(rig) == [("toolu_nested", "completed", True)]
