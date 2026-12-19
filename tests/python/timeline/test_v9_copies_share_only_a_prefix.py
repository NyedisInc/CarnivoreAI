
from __future__ import annotations

from pathlib import Path
from typing import Callable, List

from src.core.timeline import index
from tests.python.timeline.t14x_support import notice
from tests.python.timeline.test_reader_mismatches_v9 import Recorder, Store

ASYNC = {"isAsync": True, "status": "async_launched", "agentId": "a1"}


def _common(rec: Recorder) -> None:
    rec.do("human")
    rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
    rec.do("result", "toolu_a", "launched agentId: a1", ASYNC)


def _feed(store: Store, rec: Recorder) -> None:
    store.feed(rec.pairs)
    index.advance(store.conn, store.file_id, rec.script.offset, None)
    store.conn.commit()


def _second_copy(store: Store, path: str) -> Store:
    copy = Store.__new__(Store)
    copy.dir, copy.conn, copy.conv_id = store.dir, store.conn, store.conv_id
    copy.file_id = index.add_file(store.conn, store.conv_id, path, "main", "conversation")
    return copy


def _statuses(store: Store) -> List[str]:
    return sorted(t["status"] for t in store.agents() if t["tool_use_id"] == "toolu_a")


def _ends(rec: Recorder) -> None:
    rec.do("queue", "enqueue", notice("a1", "completed", tool_use="toolu_a"))
    rec.do("user", notice("a1", "completed", tool_use="toolu_a"), origin={"kind": "task-notification"})


def _diverged(tmp_path: Path, own_way: Callable[[Recorder], None]) -> Store:
    a, b = Recorder(), Recorder()
    for rec in (a, b):
        _common(rec)
    _ends(a)
    own_way(b)
    store = Store(tmp_path, "/x/a.jsonl")
    _feed(store, a)
    _feed(_second_copy(store, "/x/b.jsonl"), b)
    return store


def test_a_copy_that_went_its_own_way_does_not_take_the_other_copys_end(tmp_path: Path) -> None:
    store = _diverged(tmp_path, lambda rec: (rec.do("human", "another way"), rec.do("reply", "went on")))
    assert _statuses(store) == ["completed", "running"]


def test_a_copy_that_is_a_prefix_still_takes_the_end(tmp_path: Path) -> None:
    for stale_first in (True, False):
        full, short = Recorder(), Recorder()
        _common(full)
        _common(short)
        _ends(full)
        first, second = (short, full) if stale_first else (full, short)
        base = tmp_path / ("s" if stale_first else "f")
        base.mkdir()
        store = Store(base, "/x/one.jsonl")
        _feed(store, first)
        _feed(_second_copy(store, "/x/two.jsonl"), second)
        assert _statuses(store) == ["completed", "completed"], stale_first


def _feed_head(store: Store, rec: Recorder) -> None:
    for start, events in rec.pairs:
        index.apply_events(store.conn, store.conv_id, store.file_id, events, start, True)
    store.conn.commit()


def test_the_latest_end_between_copies_wins(tmp_path: Path) -> None:
    short, full = Recorder(), Recorder()
    for rec in (short, full):
        _common(rec)
        rec.do("user", notice("a1", "failed", tool_use="toolu_a"), origin={"kind": "task-notification"})
    full.do("user", notice("a1", "completed", tool_use="toolu_a"), origin={"kind": "task-notification"})
    store = Store(tmp_path, "/x/one.jsonl")
    _feed_head(store, short)
    other = _second_copy(store, "/x/two.jsonl")
    _feed_head(other, full)
    assert _statuses(store) == ["completed", "completed"]
