
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, List

import pytest

from src.api import session_listing_collections as collections
from src.api import session_sleep_routes
from src.core.db_reuse.change_cache import ChangeCache
from src.core.federation import peer_serve


def _database(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t(n)")
    conn.commit()
    return conn


def _commit(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()


def _held_load(value: str, inside: threading.Event, go: threading.Event) -> Callable[[], str]:
    def load() -> str:
        inside.set()
        assert go.wait(5)
        return value
    return load


def _thread(into: List[Any], call: Callable[[], Any]) -> threading.Thread:
    thread = threading.Thread(target=lambda: into.append(call()), daemon=True)
    thread.start()
    return thread


def test_a_slow_load_does_not_hold_up_another_key(tmp_path: Path) -> None:
    db = tmp_path / "a.db"
    _database(db)
    cache, inside, go, slow, fast = ChangeCache(), threading.Event(), threading.Event(), [], []
    first = _thread(slow, lambda: cache.fetch(db, "slow", _held_load("s", inside, go)))
    assert inside.wait(5)
    other = _thread(fast, lambda: cache.fetch(db, "fast", lambda: "f"))
    other.join(2)
    answered = list(fast)
    go.set()
    first.join(5)
    other.join(5)
    assert answered == ["f"]


def test_callers_queued_behind_a_load_share_one_more_load(tmp_path: Path) -> None:
    db = tmp_path / "a.db"
    writer = _database(db)
    cache, inside, go, got, loads = ChangeCache(), threading.Event(), threading.Event(), [], []

    def reload() -> str:
        loads.append(1)
        _commit(writer)
        return "new"

    first = _thread(got, lambda: cache.fetch(db, "k", _held_load("old", inside, go)))
    assert inside.wait(5)
    _commit(writer)
    queued = [_thread(got, lambda: cache.fetch(db, "k", reload)) for _ in range(5)]
    threading.Event().wait(0.3)
    go.set()
    for thread in [first, *queued]:
        thread.join(5)
    assert len(loads) == 1
    assert sorted(got) == ["new"] * 5 + ["old"]
    assert cache.fetch(db, "k", lambda: "after") == "after"


def test_a_value_loaded_while_the_file_was_replaced_is_not_kept(tmp_path: Path) -> None:
    db, fresh = tmp_path / "a.db", tmp_path / "b.db"
    _commit(_database(db))
    cache, inside, go, got = ChangeCache(), threading.Event(), threading.Event(), []
    cache.fetch(db, "other", lambda: 0)
    first = _thread(got, lambda: cache.fetch(db, "k", _held_load("old file", inside, go)))
    assert inside.wait(5)
    _commit(_database(fresh))
    os.replace(fresh, db)
    cache.fetch(db, "other", lambda: 1)
    go.set()
    first.join(5)
    assert cache.fetch(db, "k", lambda: "new file") == "new file"


def test_paired_computers_share_one_asleep_read_and_a_withheld_one_gets_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    reads, asked = [], []
    session_sleep_routes.PEER_ASLEEP_CACHE.invalidate()
    monkeypatch.setattr(peer_serve, "serve_asleep_to_peer", lambda open_db, **kw: reads.append(kw) or [{"session_uuid": "u"}])
    monkeypatch.setattr(peer_serve, "withheld", lambda open_db, iid: asked.append(iid) or iid == "contained")

    async def run() -> List[Any]:
        return [await session_sleep_routes._peer_asleep_rows(include_swarm=False, caller_install_id=iid)
                for iid in ("one", "two", "contained", "two")]

    answers = asyncio.run(run())
    session_sleep_routes.PEER_ASLEEP_CACHE.invalidate()
    assert answers == [[{"session_uuid": "u"}]] * 2 + [[], [{"session_uuid": "u"}]]
    assert len(reads) == 1 and reads[0].get("caller_install_id") is None
    assert asked == ["one", "two", "contained", "two"]


def test_records_leaves_out_what_asleep_sends_and_keeps_it_when_asleep_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = [{"session_uuid": "s", "lifecycle": "stopped"}, {"session_uuid": "w", "lifecycle": "running"},
              {"session_uuid": "r", "lifecycle": "running"}]

    async def records(state: Any, keep: Callable[[dict], bool], **_: Any) -> List[dict]:
        return [row for row in stored if keep(row)]

    async def asleep(*_: Any) -> List[dict]:
        return [stored[0], {"session_uuid": "w", "lifecycle": "stopped"}]

    async def dump(rows: List[dict]) -> List[dict]:
        return list(rows)

    monkeypatch.setattr(collections, "stored_record_rows", records)
    monkeypatch.setattr(collections, "asleep_record_rows", asleep)
    monkeypatch.setattr(collections, "_dump", dump)
    monkeypatch.setattr(collections, "is_asleep", lambda row: row["session_uuid"] == "s")
    order = sorted(collections.listing_collections(SimpleNamespace()), key=lambda c: c.tier)
    names = [c.name for c in order]
    assert names.index("asleep") < names.index("records")

    async def run(with_asleep: bool) -> List[str]:
        context: dict = {}
        if with_asleep:
            await collections.build_asleep(None, context)
        return [row["session_uuid"] for row in (await collections.build_records(None, context)).rows]

    assert asyncio.run(run(True)) == ["w", "r"]
    assert asyncio.run(run(False)) == ["s", "w", "r"]


def test_a_pass_never_sends_a_cached_asleep_row(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = [{"session_uuid": "s"}]

    async def assemble(*_: Any) -> List[dict]:
        return list(stored)

    async def dump(rows: List[dict]) -> List[dict]:
        return list(rows)

    monkeypatch.setattr(session_sleep_routes, "_assemble_asleep_rows", assemble)
    monkeypatch.setattr(collections, "_dump", dump)

    async def run() -> List[List[dict]]:
        first = (await collections.build_asleep(None, {})).rows
        stored.clear()
        return [first, (await collections.build_asleep(None, {})).rows]

    try:
        assert asyncio.run(run()) == [[{"session_uuid": "s"}], []]
    finally:
        session_sleep_routes.ASLEEP_CACHE.invalidate()
