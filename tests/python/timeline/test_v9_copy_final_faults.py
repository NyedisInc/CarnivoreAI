
from __future__ import annotations

from pathlib import Path
from typing import Dict, Tuple

import pytest

from src.core.timeline import index
from tests.python.timeline.t14x_support import notice
from tests.python.timeline.test_reader_mismatches_v9 import STOP_MESSAGE, Recorder, Store
from tests.python.timeline.test_v9_copies_share_only_a_prefix import _common, _feed, _second_copy

STATUS = "SELECT f.real_path, t.status FROM threads t JOIN files f ON f.file_id = t.file_id WHERE t.thread_kind = 'agent' AND t.tool_use_id = 'toolu_a'"


def _by_file(store: Store) -> Dict[str, str]:
    return dict(store.conn.execute(STATUS).fetchall())


def _stop(rec: Recorder) -> None:
    rec.do("user", [{"type": "tool_result", "tool_use_id": "toolu_stop", "content": "x"}], toolUseResult={"message": STOP_MESSAGE, "task_id": "a1", "task_type": "local_agent"})


@pytest.mark.parametrize("stop_in", ["/x/a.jsonl", "/x/b.jsonl"])
@pytest.mark.parametrize("stale_first", [True, False])
def test_a_taskstop_ends_the_run_in_its_own_file_not_a_diverged_copy(tmp_path: Path, stop_in: str, stale_first: bool) -> None:
    stopped, own_way = Recorder(), Recorder()
    for rec in (stopped, own_way):
        _common(rec)
    stopped.do("human", "second prompt")
    _stop(stopped)
    own_way.do("human", "a different second prompt that the stopped copy never saw")
    own_way.do("reply", "went another way")
    other = "/x/b.jsonl" if stop_in == "/x/a.jsonl" else "/x/a.jsonl"
    store = Store(tmp_path, stop_in)
    second = _second_copy(store, other)
    for who, rec in ((second, own_way), (store, stopped)) if stale_first else ((store, stopped), (second, own_way)):
        _feed(who, rec)
    assert _by_file(store) == {stop_in: "stopped", other: "running"}


def _resumed_pair() -> Tuple[Recorder, Recorder]:
    a, b = Recorder(), Recorder()
    for rec in (a, b):
        _common(rec)
        rec.do("queue", "enqueue", notice("a1", "completed", tool_use="toolu_a"))
        rec.do("user", notice("a1", "completed", tool_use="toolu_a"), origin={"kind": "task-notification"})
    a.do("human", "second prompt")
    a.do("call", "SendMessage", "toolu_send", to="a1", message="go on")
    a.do("queue", "enqueue", notice("a1", "failed", tool_use="toolu_send"))
    a.do("user", notice("a1", "failed", tool_use="toolu_send"), origin={"kind": "task-notification"})
    b.do("human", "another second prompt")
    b.do("reply", "went another way")
    return a, b


@pytest.mark.parametrize("stale_first", [True, False])
def test_a_resumed_agents_end_does_not_reach_a_copy_that_had_already_diverged(tmp_path: Path, stale_first: bool) -> None:
    a, b = _resumed_pair()
    store = Store(tmp_path, "/x/a.jsonl")
    other = _second_copy(store, "/x/b.jsonl")
    for who, rec in ((other, b), (store, a)) if stale_first else ((store, a), (other, b)):
        _feed(who, rec)
    assert _by_file(store) == {"/x/a.jsonl": "failed", "/x/b.jsonl": "completed"}


def test_a_resumed_agents_end_still_reaches_a_copy_that_is_a_prefix(tmp_path: Path) -> None:
    a, _ = _resumed_pair()
    stale = Recorder()
    for _ in range(1):
        _common(stale)
        stale.do("queue", "enqueue", notice("a1", "completed", tool_use="toolu_a"))
        stale.do("user", notice("a1", "completed", tool_use="toolu_a"), origin={"kind": "task-notification"})
        stale.do("human", "second prompt")
    store = Store(tmp_path, "/x/a.jsonl")
    other = _second_copy(store, "/x/b.jsonl")
    _feed(other, stale)
    _feed(store, a)
    assert _by_file(store) == {"/x/a.jsonl": "failed", "/x/b.jsonl": "failed"}
