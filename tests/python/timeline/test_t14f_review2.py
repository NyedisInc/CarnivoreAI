
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Tuple

import pytest

from src.core.timeline import index
from tests.python.timeline.t14x_support import Script, notice
from tests.python.timeline.test_t14f_nested_end import SPAWNER, TwoFiles

X = "a2222222222222222"
Y = "a3333333333333333"


def agents(rig: TwoFiles) -> List[Tuple[Any, ...]]:
    rows = rig.conn.execute("SELECT tool_use_id, status, end_off, end_file_id = ? FROM threads WHERE thread_kind = 'agent' ORDER BY start_off, rowid",
                            (rig.agent_id,)).fetchall()
    return [tuple(r) for r in rows]


def sync_launch_with_own_result(rig: TwoFiles) -> None:
    rig.feed("agent", "human")
    rig.feed("agent", "call", "Agent", "toolu_r1", subagent_type="general-purpose")
    rig.feed("agent", "result", "toolu_r1", "plain sync answer")


def reset_main(rig: TwoFiles, *notices: str) -> None:
    index.drop_file_rows(rig.conn, rig.main_id)
    rig.conn.commit()
    rig.main = Script()
    rig.feed("main", "human")
    for text in notices:
        rig.feed("main", "queue", "enqueue", text)



@pytest.mark.parametrize("main_first", [True, False], ids=["main_notice_first", "own_result_first"])
def test_the_threads_own_end_outranks_a_main_end_in_every_arrival_order(tmp_path: Path, main_first: bool) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    if main_first:
        rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r1"))
        sync_launch_with_own_result(rig)
    else:
        sync_launch_with_own_result(rig)
        rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r1"))
    (row,) = agents(rig)
    assert row[1] == "done" and row[3] == 1


def test_a_main_reset_keeps_the_threads_own_end(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r1"))
    sync_launch_with_own_result(rig)
    fresh = agents(rig)
    reset_main(rig, notice(X, status="killed", tool_use="toolu_r1"))
    assert agents(rig) == fresh and fresh[0][1] == "done"


def test_a_main_reset_that_drops_the_notice_leaves_the_own_end(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r1"))
    sync_launch_with_own_result(rig)
    reset_main(rig)
    (row,) = agents(rig)
    assert row[1] == "done" and row[2] is not None and row[3] == 1



def test_a_main_end_for_a_resume_launched_elsewhere_does_not_close_the_run_main_holds(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "call", "Agent", "toolu_r1", subagent_type="general-purpose")
    rig.feed("main", "result", "toolu_r1", f"Async agent launched successfully. agentId: {X}", {"isAsync": True, "status": "async_launched", "agentId": X})
    rig.feed("main", "queue", "enqueue", notice(X, status="completed", tool_use="toolu_r1"))
    rig.launch_in_agent_file(call_id="toolu_r2", agent=X)
    rig.feed("main", "queue", "enqueue", notice(X, status="killed", tool_use="toolu_r2"))
    by_call = {r[0]: r[1] for r in agents(rig)}
    assert by_call == {"toolu_r1": "completed", "toolu_r2": "killed"}



def test_ends_main_delivered_survive_an_agent_file_reset_and_unrelated_ends(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(X, tool_use="toolu_n1"))
    rig.launch_in_agent_file(call_id="toolu_n1", agent=X)
    index.drop_file_rows(rig.conn, rig.agent_id)
    rig.conn.commit()
    for i in range(3):
        rig.feed("main", "queue", "enqueue", notice(f"b{i:016x}", tool_use=f"toolu_x{i}"))
    rig.agent = Script(file_key=SPAWNER, sidechain=True)
    rig.launch_in_agent_file(call_id="toolu_n1", agent=X)
    (row,) = agents(rig)
    assert row[1] == "completed"



def test_a_thread_still_closes_when_its_reset_file_is_removed_and_returns(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("main", "queue", "enqueue", notice(X, tool_use="toolu_n1"))
    rig.launch_in_agent_file(call_id="toolu_n1", agent=X)
    index.drop_file_rows(rig.conn, rig.agent_id)
    index.mark_gone(rig.conn, rig.agent_id)
    rig.conn.commit()
    rig.agent = Script(file_key=SPAWNER, sidechain=True)
    rig.launch_in_agent_file(call_id="toolu_n1", agent=X)
    index.advance(rig.conn, rig.agent_id, 9999, None)
    rig.conn.commit()
    status = rig.conn.execute("SELECT status FROM threads WHERE thread_kind='agent'").fetchone()[0]
    assert status == "completed"
