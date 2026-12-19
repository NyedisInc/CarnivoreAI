
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Tuple

import pytest

from tests.python.timeline.t14x_support import notice
from tests.python.timeline.test_t14f_nested_end import TwoFiles

A = "a5555555555555555"
LAUNCH, SEND = "toolu_launch", "toolu_send"


def runs(rig: TwoFiles) -> List[Tuple[Any, ...]]:
    rows = rig.conn.execute("SELECT tool_use_id, status, end_off IS NOT NULL FROM threads WHERE thread_kind = 'agent' ORDER BY start_off, rowid").fetchall()
    return [tuple(r) for r in rows]


def launch_in_main(rig: TwoFiles) -> None:
    rig.feed("main", "call", "Agent", LAUNCH, subagent_type="general-purpose")
    rig.feed("main", "result", LAUNCH, f"Async agent launched successfully. agentId: {A}", {"isAsync": True, "status": "async_launched", "agentId": A})


def resume_ends(rig: TwoFiles) -> None:
    rig.feed("main", "queue", "enqueue", notice(A, status="completed"))
    rig.feed("main", "call", "SendMessage", SEND, to=A, message="go on")
    rig.feed("main", "result", SEND, "queued", {"success": True})
    rig.feed("main", "queue", "enqueue", notice(A, status="failed", tool_use=SEND))


@pytest.mark.parametrize("launch_in", ["main", "agent_file"])
def test_the_end_under_a_sendmessage_id_closes_the_thread_failed(tmp_path: Path, launch_in: str) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    if launch_in == "main":
        launch_in_main(rig)
    else:
        rig.launch_in_agent_file(call_id=LAUNCH, agent=A)
    resume_ends(rig)
    assert runs(rig) == [(LAUNCH, "failed", True)]


def test_the_agent_file_launch_arriving_after_the_ends_gives_the_same_rows(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    resume_ends(rig)
    rig.launch_in_agent_file(call_id=LAUNCH, agent=A)
    assert runs(rig) == [(LAUNCH, "failed", True)]


def test_a_task_resume_whose_launch_arrives_after_its_end_takes_the_end_back(tmp_path: Path) -> None:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    launch_in_main(rig)
    rig.feed("main", "queue", "enqueue", notice(A, status="completed", tool_use=LAUNCH))
    rig.feed("main", "queue", "enqueue", notice(A, status="failed", tool_use="toolu_r2"))
    assert runs(rig) == [(LAUNCH, "completed", True)]
    rig.launch_in_agent_file(call_id="toolu_r2", agent=A)
    assert sorted(runs(rig)) == [(LAUNCH, "completed", True), ("toolu_r2", "failed", True)]
