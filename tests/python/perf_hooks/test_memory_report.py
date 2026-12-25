
from __future__ import annotations

import asyncio
import json
import sys
import time
from contextlib import closing
from pathlib import Path
from types import ModuleType

import pytest

from src.api import perf_routes
from src.core import db
from src.core.perf_hooks import memory_report, sampler
from tests.python.route_tests.harness import client_for

SECRET = "zz-never-in-the-answer-"
URL = "/dev/perf/memory"


@pytest.fixture(scope="module")
def answer() -> dict:
    probe = ModuleType("src.memory_probe_stand_in")

    class Store:

        def __init__(self) -> None:
            self.rows = [SECRET + "row" + "x" * 1000 + str(i) for i in range(5000)]

    Store.__module__, Store.__qualname__ = probe.__name__, "Store"
    probe.CACHE = {f"{SECRET}{i}": f"{SECRET}value{i}" + "y" * 2000 for i in range(2000)}
    probe.STORE = Store()
    sys.modules[probe.__name__] = probe
    try:
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(memory_report, "MAX_WALK_SECONDS", 600.0)
            return memory_report.take(sampler.MAX_TOP)
    finally:
        del sys.modules[probe.__name__]


def test_a_cache_and_a_store_inside_an_object_are_named_with_their_size(answer: dict) -> None:
    held = {row["holder"]: row for row in answer["holders"]}
    cache, rows = held["src.memory_probe_stand_in.CACHE"], held["src.memory_probe_stand_in.Store.rows"]
    assert cache["entries"] == 2000 and 4_000_000 < cache["bytes"] < 5_500_000
    assert rows["entries"] == 5000 and 5_000_000 < rows["bytes"] < 6_000_000
    footprint = answer["process"]["footprint_bytes"]
    assert answer["walk"]["complete"] is True and (footprint > 10_000_000 if sys.platform == "darwin" else footprint is None)


def test_no_value_ever_leaves_the_walk(answer: dict) -> None:
    assert SECRET not in json.dumps(answer)


def test_the_standstill_figure_sees_a_blocked_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory_report, "take", lambda top: time.sleep(0.3) or {"process": {"footprint_bytes": 1}, "walk": {}})

    async def blocked() -> dict:
        asyncio.get_running_loop().call_later(0.05, time.sleep, 0.12)
        return await memory_report.report(5)

    assert 110 <= asyncio.run(blocked())["stood_still_ms"] < 1000


def test_the_route_is_the_owners_and_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    client = client_for(perf_routes.router)
    refused = client.post(URL, json={}, headers={"Authorization": "Bearer cak_fixture"})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "memory_report_owner_only"
    assert client_for(perf_routes.router, signed_in=False).post(URL, json={}).status_code in (401, 403)
    with sampler.one_at_a_time():
        assert client.post(URL, json={}).status_code == 409


@pytest.mark.asyncio
async def test_the_tool_answers_an_agent_here_and_refuses_an_outside_client(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.mcp import tools
    from src.core.mcp.caller import AgentCaller

    async def fake(top: int) -> dict:
        return {"top": top}

    monkeypatch.setattr(memory_report, "report", fake)
    pane = {"session_id": "ses_test", "tmux_name": "carnivore_test", "current_session_id": "ses_test"}
    ok = await tools.call_tool(None, AgentCaller(**pane), "perf_profile", {"memory": True, "top": 7})
    assert json.loads(ok["content"][0]["text"]) == {"top": 7}
    for outsider in (AgentCaller(**pane, token_name="script"), AgentCaller(**pane, proxied_agent_id=4)):
        assert (await tools.call_tool(None, outsider, "perf_profile", {"memory": True})).get("isError")


def test_a_shared_answer_leaves_when_it_runs_out_and_not_at_the_next_question() -> None:
    from src.core.read_caches.peer_share import SharedAnswers

    async def run() -> None:
        answers = SharedAnswers(0.1)

        async def build() -> bytes:
            return b"page"

        await answers.get("k", build)
        assert await answers.get("k", build) == b"page" and len(answers._done) == 1
        await asyncio.sleep(0.06)
        answers.invalidate()
        await answers.get("k", build)
        await asyncio.sleep(0.06)
        assert len(answers._done) == 1
        await asyncio.sleep(0.08)
        assert not answers._done

    asyncio.run(run())


def _openers(folder: Path) -> dict:
    from src.core.pack.jobs import store as jobs
    from src.core.pipeline import plugin_db
    from src.core.stats import pack_scope, store as stats
    from src.core.work.storage import WorkStorage

    core = db.db_path_for(folder)
    return {"carnivore": db.connect(core), "work store": WorkStorage(folder / "w", folder)._open(True), "stats scope": pack_scope._open_app_read(core),
            "stats": stats._open_read_only(core), "pipeline": plugin_db._connect(folder / "p.db"), "pack jobs": jobs._open(folder / "j.db")}


def test_every_big_database_is_read_through_the_shared_mapping(tmp_path: Path) -> None:
    for name, conn in _openers(tmp_path).items():
        with closing(conn):
            assert conn.execute("PRAGMA mmap_size").fetchone()[0] == db.MMAP_BYTES, name


def test_the_task_manager_reads_through_cores_own_connection(tmp_path: Path) -> None:
    from src.core.db_reuse import datastore_pool
    from src.core.work.storage import WorkStorage

    storage = WorkStorage(tmp_path / "w", tmp_path)
    storage.connect(True).close()
    path = db.db_path_for(tmp_path)
    try:
        with closing(datastore_pool.lend(path)) as core, closing(storage.connect_read()) as ours, storage.read_scope():
            scoped = storage.connect(False)
            assert ours._conn is core._conn and scoped._conn._conn is core._conn
    finally:
        datastore_pool.forget(path)


def test_the_file_list_lets_the_raw_folder_listing_go_and_reads_it_again_when_asked(tmp_path: Path) -> None:
    from src.core import transcript_corpus_discover as discover

    sub = tmp_path / "slug" / "conv" / discover.SUBAGENTS_DIRNAME
    (sub / "deep").mkdir(parents=True)
    names = ["a.jsonl", "a.meta.json", "z.jsonl", "z.meta.json"]
    for name in names:
        (sub / name).write_text("{}")
    cache = discover.DirListingCache()
    walked = discover.discover_corpus_detailed(tmp_path, cache)
    assert [e.abs_path for e in walked.entries] == [f"{sub}/a.jsonl", f"{sub}/z.jsonl"]
    assert walked.unrecognised_count == 2 and walked.unrecognised_sample == [f"slug/conv/subagents/{n}" for n in names[1::2]]
    assert [listing for _, listing, _ in cache._dirs.values()] == [None] * len(cache._dirs) and cache._dirs
    assert [name for name, _ in cache.listing(sub)] == ["a.jsonl", "a.meta.json", "deep", "z.jsonl", "z.meta.json"]
    assert discover.discover_corpus_detailed(tmp_path, cache).entries == walked.entries


def test_a_scan_row_carries_no_dict_and_refuses_a_wrong_number_of_columns() -> None:
    from dataclasses import fields

    from src.core.transcript_manifest.scan import Observed, Row

    count = len(fields(Row))
    row = Row.from_values(list(range(count)))
    assert not hasattr(row, "__dict__") and not hasattr(Observed.__new__(Observed), "__dict__")
    assert [getattr(row, f.name) for f in fields(Row)] == list(range(count))
    with pytest.raises(ValueError):
        Row.from_values(list(range(count - 1)))
