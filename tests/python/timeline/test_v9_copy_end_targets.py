
from __future__ import annotations

from pathlib import Path
from typing import Dict, Tuple

import pytest

from tests.python.timeline.t14x_support import notice
from tests.python.timeline.test_reader_mismatches_v9 import STOP_MESSAGE, Recorder
from tests.python.timeline.test_v9_copies_share_only_a_prefix import _common
from tests.python.timeline.test_v9_copy_evidence_ranges import TASK, _two

ASYNC = {"isAsync": True, "status": "async_launched", "agentId": "a1"}


def _runs(store) -> Dict[Tuple[str, str], str]:  # type: ignore[no-untyped-def]
    got = store.conn.execute("SELECT f.real_path, t.tool_use_id, t.status FROM threads t JOIN files f ON f.file_id = t.file_id WHERE t.thread_kind = 'agent'")
    return {(path, call): status for path, call, status in got}


@pytest.mark.parametrize("stale_first", [True, False])
def test_a_stop_ends_the_run_of_its_own_file_not_a_newer_run_of_another_copy(tmp_path: Path, stale_first: bool) -> None:
    resumed, stopped = Recorder(), Recorder()
    for rec in (resumed, stopped):
        _common(rec)
    resumed.do("call", "Agent", "toolu_b", subagent_type="general-purpose")
    resumed.do("result", "toolu_b", "launched agentId: a1", ASYNC)
    for _ in range(3):
        stopped.do("reply", "waiting")
    stopped.do("user", [{"type": "tool_result", "tool_use_id": "toolu_stop", "content": "x"}], toolUseResult={"message": STOP_MESSAGE, "task_id": "a1", "task_type": "local_agent"})
    got = _runs(_two(tmp_path, resumed, stopped, stale_first))
    assert got[("/x/b.jsonl", "toolu_a")] == "stopped" and got[("/x/a.jsonl", "toolu_b")] == "running"


@pytest.mark.parametrize("stale_first", [True, False])
def test_a_synchronous_launch_names_its_agent_for_the_copy_evidence(tmp_path: Path, stale_first: bool) -> None:
    held, own = Recorder(), Recorder()
    for rec in (held, own):
        rec.do("human")
        rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
        rec.do("result", "toolu_a", "plain answer")
        rec.do("queue", "enqueue", notice("a1", "completed", tool_use="toolu_a"))
        rec.do("user", notice("a1", "completed", tool_use="toolu_a"), origin=TASK["origin"])
    held.do("human", "second prompt")
    held.do("user", [{"type": "tool_result", "tool_use_id": "toolu_stop", "content": "x"}], toolUseResult={"message": STOP_MESSAGE, "task_id": "a1", "task_type": "local_agent"})
    own.do("human", "z")
    own.do("reply", "went another way")
    assert _runs(_two(tmp_path, held, own, stale_first)) == {("/x/a.jsonl", "toolu_a"): "stopped", ("/x/b.jsonl", "toolu_a"): "completed"}
