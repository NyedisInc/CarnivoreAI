
from __future__ import annotations

import asyncio
import json
import time
from functools import partial
from typing import Any, Dict, List

import pytest
from structlog.testing import capture_logs

from src.core.event_hub import EventHub
from src.core.listing_push import pass_timing
from src.core.listing_push.publisher import Collection, CollectionResult, ListingPublisher
from src.core.perf_hooks import executors

BIG = "x" * 1000
BOUND = 20_000


class _StoreClient:

    def __init__(self, hub: EventHub, publisher: ListingPublisher) -> None:
        self.stream = hub.register().stream
        self.publisher = publisher
        self.live, self.seq, self.resyncs = False, 0, 0
        self.rows: Dict[str, Dict[str, Any]] = {}

    async def hello(self) -> None:
        self.resyncs += 1
        snap = await self.publisher.snapshot()
        self.seq, self.live = snap["seq"], True
        self.rows = {r["id"]: dict(r) for r in snap["collections"]["list"]["rows"]}

    async def drain(self) -> None:
        while self.stream.queued_items:
            frame = json.loads(await self.stream.get())
            if not self.live or frame["seq"] <= self.seq:
                continue
            if frame["seq"] > self.seq + 1:
                await self.hello()
                continue
            for up in frame["changes"].get("list", {}).get("upsert", []):
                self.rows.setdefault(up["key"], {}).update(up["fields"])
            for key in frame["changes"].get("list", {}).get("remove", []):
                self.rows.pop(key, None)
            self.seq = frame["seq"]


def _world(rows: List[Dict[str, Any]], heard: List[Dict[str, Any]]):
    hub = EventHub(max_bytes=BOUND)

    async def build(_context: Dict[str, Any]) -> CollectionResult:
        return CollectionResult(rows=[dict(r) for r in rows])

    publisher = ListingPublisher([Collection("list", build, lambda r: r["id"])], partial(hub.publish, refuse_oversize=True),
                                 lambda: hub.client_count, on_change=heard.append)
    return hub, publisher


def test_the_first_pass_carries_no_rows_and_a_too_big_frame_becomes_a_gap() -> None:
    async def scenario() -> None:
        rows = [{"id": f"s{i}", "status": "idle", "notes": BIG} for i in range(40)]
        heard: List[Dict[str, Any]] = []
        hub, publisher = _world(rows, heard)
        window = _StoreClient(hub, publisher)

        first = await publisher.run_pass()
        assert first["changes"] == {} and first["seq"] == 1
        assert len(heard[0]["list"]["upsert"]) == 40, "the server's own listener still gets the real changes"
        assert not window.stream.closed, "the first list closed the window"
        await window.hello()
        await window.drain()
        assert window.rows == {r["id"]: r for r in rows} and window.resyncs == 1

        rows[3]["status"] = "working"
        small = await publisher.run_pass()
        await window.drain()
        assert small["seq"] == 2 and window.rows["s3"]["status"] == "working" and window.resyncs == 1

        for row in rows:
            row["notes"] = BIG + "y"
        del rows[0]
        big = await publisher.run_pass()
        assert big["changes"] == {} and big["seq"] == 4 == publisher.seq, "the sequence skips 3"
        assert not window.stream.closed and hub.client_count == 1
        await window.drain()
        assert window.resyncs == 2 and window.rows == {r["id"]: r for r in rows}

        rows[5]["status"] = "working"
        await publisher.run_pass()
        await window.drain()
        assert window.resyncs == 2 and window.rows == {r["id"]: r for r in rows}

    asyncio.run(scenario())


def test_every_other_publisher_keeps_the_old_answer_to_a_too_big_frame() -> None:
    async def scenario() -> None:
        hub = EventHub(max_bytes=100)
        client = hub.register()
        assert hub.publish({"type": "x", "body": BIG}) == 0
        assert client.stream.overflowed, "a frame that cannot be replaced must still make the client reconnect and re-read"

    asyncio.run(scenario())


def test_only_the_first_and_the_slow_passes_write_a_line_and_it_names_the_slow_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pass_timing, "SLOW_PASS_SECONDS", 0.2)
    delay = 0.0

    @pass_timing.recorded("live")
    async def live_build() -> List[Dict[str, Any]]:
        pass_timing.lap("tmux")
        await asyncio.to_thread(time.sleep, delay)
        pass_timing.lap("transcripts")
        return [{"id": "secret-name"}]

    async def build_list(_context: Dict[str, Any]) -> CollectionResult:
        rows = await live_build()
        pass_timing.absorb("live")
        return CollectionResult(rows=rows)

    async def build_quick(_context: Dict[str, Any]) -> CollectionResult:
        return CollectionResult(rows=[{"id": "a"}, {"id": "b"}])

    async def scenario() -> List[Dict[str, Any]]:
        nonlocal delay
        executors.configure_default_executor(asyncio.get_running_loop())
        publisher = ListingPublisher([Collection("list", build_list, lambda r: r["id"], tier=0),
                                      Collection("recent", build_quick, lambda r: r["id"], tier=0)], lambda _f: 0, lambda: 1)
        with capture_logs() as logs:
            await publisher.run_pass()
            await publisher.run_pass()
            delay = 0.3
            await publisher.run_pass()
        return [entry for entry in logs if entry["event"] == pass_timing.EVENT]

    first, slow = asyncio.run(scenario())
    assert first["first"] is True and slow["first"] is False
    assert slow["slowest"] == "list" and slow["rows"] == {"list": 1, "recent": 2} and slow["live_builds"] == 1
    assert slow["stages_ms"]["transcripts"] >= 290 > slow["stages_ms"]["tmux"]
    assert slow["total_ms"] >= slow["collections_ms"]["list"] >= 290 > slow["collections_ms"]["recent"]
    assert {"thread_wait_ms", "lock_wait_ms", "loop_wait_ms"} <= set(slow) and slow["joined_build"] is False
    assert "secret-name" not in json.dumps(slow)


def test_a_wait_for_a_thread_is_told_apart_from_the_work(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> Dict[str, Any]:
        loop = asyncio.get_running_loop()
        loop.set_default_executor(executors.InteractivePool(max_workers=1))

        async def build(_context: Dict[str, Any]) -> CollectionResult:
            await asyncio.to_thread(lambda: None)
            pass_timing.lap("names")
            return CollectionResult(rows=[])

        blocker = loop.run_in_executor(None, time.sleep, 0.3)
        with capture_logs() as logs:
            await ListingPublisher([Collection("list", build, lambda r: None)], lambda _f: 0, lambda: 1).run_pass()
        await blocker
        return next(entry for entry in logs if entry["event"] == pass_timing.EVENT)

    line = asyncio.run(scenario())
    assert line["waits_ms"]["names"]["thread"] >= 200 and line["thread_wait_ms"] >= 200
