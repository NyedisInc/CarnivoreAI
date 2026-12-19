
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pytest

from src.core.timeline import index_agent_ends
from tests.python.timeline.t14x_support import notice
from tests.python.timeline.test_reader_mismatches_v9 import Recorder, Store
from tests.python.timeline.test_v9_copies_share_only_a_prefix import _common, _feed, _second_copy
from tests.python.timeline.test_v9_copy_final_faults import _by_file, _stop

TASK = {"origin": {"kind": "task-notification"}}


def _done(rec: Recorder, status: str = "completed", call: str = "toolu_a") -> None:
    rec.do("queue", "enqueue", notice("a1", status, tool_use=call))
    rec.do("user", notice("a1", status, tool_use=call), origin=TASK["origin"])


def _done_for(rec: Recorder, agent: str, call: str) -> None:
    rec.do("queue", "enqueue", notice(agent, "completed", tool_use=call))
    rec.do("user", notice(agent, "completed", tool_use=call), origin=TASK["origin"])


def _two(tmp_path: Path, held: Recorder, other: Recorder, stale_first: bool) -> Store:
    store = Store(tmp_path, "/x/a.jsonl")
    second = _second_copy(store, "/x/b.jsonl")
    for who, rec in ((second, other), (store, held)) if stale_first else ((store, held), (second, other)):
        _feed(who, rec)
    return store


def _own_way(rec: Recorder, length: int) -> None:
    rec.do("human", "z" * length)
    rec.do("reply", "went another way")


@pytest.mark.parametrize("stale_first", [True, False])
@pytest.mark.parametrize("length", [5, 400, 600, 5000])
@pytest.mark.parametrize("end", ["notice", "stop"])
def test_a_copy_with_its_own_long_prompt_never_takes_the_other_copys_end(tmp_path: Path, end: str, length: int, stale_first: bool) -> None:
    held, own = Recorder(), Recorder()
    for rec in (held, own):
        _common(rec)
    _done(held) if end == "notice" else _stop(held)
    _own_way(own, length)
    assert _by_file(_two(tmp_path, held, own, stale_first)) == {"/x/a.jsonl": "completed" if end == "notice" else "stopped", "/x/b.jsonl": "running"}


@pytest.mark.parametrize("stale_first", [True, False])
@pytest.mark.parametrize("length", [5, 600, 5000])
def test_a_resume_end_does_not_reach_a_copy_that_parted_with_a_long_prompt(tmp_path: Path, length: int, stale_first: bool) -> None:
    held, own = Recorder(), Recorder()
    for rec in (held, own):
        _common(rec)
        _done(rec)
    held.do("human", "second prompt")
    held.do("call", "SendMessage", "toolu_send", to="a1", message="go on")
    _done(held, "failed", "toolu_send")
    _own_way(own, length)
    assert _by_file(_two(tmp_path, held, own, stale_first)) == {"/x/a.jsonl": "failed", "/x/b.jsonl": "completed"}


@pytest.mark.parametrize("stale_first", [True, False])
def test_a_call_with_no_result_is_not_closed_by_a_copy_that_holds_the_result(tmp_path: Path, stale_first: bool) -> None:
    held, own = Recorder(), Recorder()
    for rec in (held, own):
        rec.do("human")
        rec.do("call", "Read", "toolu_r")
        rec.do("result", "toolu_r", "text")
        rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
    held.do("human", "moving on")
    own.do("result", "toolu_a", "launched agentId: a1", {"isAsync": True, "status": "async_launched", "agentId": "a1"})
    assert _by_file(_two(tmp_path, held, own, stale_first)) == {"/x/a.jsonl": "abandoned", "/x/b.jsonl": "running"}


def _grown(turns: int) -> Recorder:
    rec = Recorder()
    _common(rec)
    _done(rec)
    for n in range(turns):
        rec.do("human", f"prompt {n}")
    rec.do("call", "SendMessage", "toolu_send", to="a1", message="go on")
    _done(rec, "failed", "toolu_send")
    return rec


@pytest.mark.parametrize("stale_first", [True, False])
@pytest.mark.parametrize("turns", [1990, 2005])
def test_a_reached_bound_does_not_hide_the_end_of_a_stale_copy(tmp_path: Path, turns: int, stale_first: bool) -> None:
    stale = Recorder()
    _common(stale)
    assert _by_file(_two(tmp_path, _grown(turns), stale, stale_first)) == {"/x/a.jsonl": "failed", "/x/b.jsonl": "failed"}


def test_the_turn_rows_of_a_file_are_read_once_per_resolve(tmp_path: Path) -> None:
    copies: List[Recorder] = [Recorder(), Recorder()]
    for rec in copies:
        rec.do("human")
        for n in range(40):
            rec.do("call", "Agent", f"toolu_{n}", subagent_type="general-purpose")
            rec.do("result", f"toolu_{n}", f"launched agentId: g{n}", {"isAsync": True, "status": "async_launched", "agentId": f"g{n}"})
            rec.do("human", f"prompt {n}")
    for n in range(40):
        _done_for(copies[0], f"g{n}", f"toolu_{n}")
    store = _two(tmp_path, copies[0], copies[1], False)
    reads: Dict[str, int] = {"n": 0}
    store.conn.set_trace_callback(lambda sql: reads.__setitem__("n", reads["n"] + int("FROM turns" in sql)))
    index_agent_ends.resolve(store.conn, store.conv_id, {f"g{n}" for n in range(40)})
    assert 0 < reads["n"] <= 8, reads
