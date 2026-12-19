
from __future__ import annotations

import random
from pathlib import Path
from typing import Callable, Dict, List, Tuple

import pytest

from src.core.timeline import index
from tests.python.timeline.t14x_support import notice
from tests.python.timeline.test_reader_mismatches_v9 import Recorder, Store
from tests.python.timeline.test_v9_copies_share_only_a_prefix import _second_copy

ASYNC = {"isAsync": True, "status": "async_launched", "agentId": "a1"}
TASK = {"origin": {"kind": "task-notification"}}
Rows = Dict[Tuple[str, str], str]


def _launch(rec: Recorder, call_id: str) -> None:
    rec.do("call", "Agent", call_id, subagent_type="general-purpose")
    rec.do("result", call_id, "launched agentId: a1", ASYNC)


def _end(rec: Recorder, call_id: str, status: str = "completed") -> None:
    rec.do("queue", "enqueue", notice("a1", status, tool_use=call_id))
    rec.do("user", notice("a1", status, tool_use=call_id), origin=TASK["origin"])


def _deliver(store: Store, rec: Recorder, upto: int = 0, since: int = 0) -> None:
    pairs = rec.pairs[since:upto or len(rec.pairs)]
    store.feed(pairs)
    last = (upto or len(rec.pairs))
    end = rec.pairs[last][0] if last < len(rec.pairs) else rec.script.offset
    index.advance(store.conn, store.file_id, end, None)
    store.conn.commit()


def _rows(store: Store) -> Rows:
    got = store.conn.execute("SELECT f.real_path, t.tool_use_id, t.status FROM threads t JOIN files f ON f.file_id = t.file_id WHERE t.thread_kind = 'agent'")
    return {(path, call): status for path, call, status in got}


def _diverging_pair() -> Tuple[Recorder, Recorder]:
    a, b = Recorder(), Recorder()
    for rec in (a, b):
        rec.do("human")
        _launch(rec, "toolu_a")
    _end(a, "toolu_a")
    a.do("human", "second prompt")
    _launch(a, "toolu_b")
    _end(a, "toolu_b")
    return a, b


@pytest.mark.parametrize("stale_first", [True, False])
def test_a_later_launchs_end_does_not_decide_an_earlier_launchs_copies(tmp_path: Path, stale_first: bool) -> None:
    a, b = _diverging_pair()
    store = Store(tmp_path, "/x/a.jsonl")
    other = _second_copy(store, "/x/b.jsonl")
    for who, rec in ((store, a), (other, b)) if not stale_first else ((other, b), (store, a)):
        _deliver(who, rec)
    assert _rows(store) == {("/x/a.jsonl", "toolu_a"): "completed", ("/x/b.jsonl", "toolu_a"): "completed", ("/x/a.jsonl", "toolu_b"): "completed"}


def _tail(rec: Recorder, rng: random.Random, steps: int) -> None:
    actions: List[Callable[[], None]] = [lambda: _end(rec, "toolu_a"), lambda: rec.do("human", f"prompt {rng.random():.6f}"), lambda: rec.do("reply", "words")]
    second = {"made": False}

    def launch_b() -> None:
        if not second["made"]:
            second["made"] = True
            _launch(rec, "toolu_b")
            _end(rec, "toolu_b", rng.choice(["completed", "failed"]))
    for _ in range(steps):
        rng.choice(actions + [launch_b])()


def _case(seed: int) -> Tuple[Recorder, Recorder]:
    rng = random.Random(seed)
    steps = rng.randint(2, 7)
    made = []
    for variant in range(2):
        rec = Recorder()
        rec.do("human")
        _launch(rec, "toolu_a")
        mine = random.Random(seed * 2 + (variant if rng.random() < 0.5 else 0))
        _tail(rec, mine, steps)
        made.append(rec)
    cut = rng.randint(3, len(made[1].pairs))
    made[1].pairs = made[1].pairs[:cut]
    return made[0], made[1]


def _delivered(tmp_path: Path, a: Recorder, b: Recorder, order: str) -> Rows:
    store = Store(tmp_path, "/x/a.jsonl")
    other = _second_copy(store, "/x/b.jsonl")
    if order == "chunks":
        done = {id(a): 0, id(b): 0}
        while any(done[id(r)] < len(r.pairs) for r in (a, b)):
            for who, rec in ((store, a), (other, b)):
                lo = done[id(rec)]
                if lo < len(rec.pairs):
                    _deliver(who, rec, min(lo + 5, len(rec.pairs)), lo)
                    done[id(rec)] = min(lo + 5, len(rec.pairs))
    else:
        for who, rec in ((store, a), (other, b)) if order == "ab" else ((other, b), (store, a)):
            _deliver(who, rec)
    return _rows(store)


@pytest.mark.parametrize("seed", range(40))
def test_two_copies_read_the_same_rows_in_any_delivery_order(tmp_path: Path, seed: int) -> None:
    a, b = _case(seed)
    got = {}
    for order in ("ab", "ba", "chunks"):
        base = tmp_path / order
        base.mkdir()
        got[order] = _delivered(base, a, b, order)
    assert got["ab"] == got["ba"] == got["chunks"], seed
