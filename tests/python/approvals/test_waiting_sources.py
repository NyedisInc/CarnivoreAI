
from __future__ import annotations

import asyncio
from typing import Callable, List

from src.core import resource_push
from src.core.approvals.inbox import ApprovalsInbox
from src.core.approvals.waiting_sources import SOURCE_WAITING, WaitingItem, WaitingRegistry


class FakeSource:

    name = "fake"

    def __init__(self) -> None:
        self._items: List[WaitingItem] = []
        self._changed: Callable[[], None] = lambda: None

    def bind(self, changed: Callable[[], None]) -> None:
        self._changed = changed

    def items(self) -> List[WaitingItem]:
        return list(self._items)

    def set(self, *items: WaitingItem) -> None:
        self._items = list(items)
        self._changed()


def _wired(monkeypatch):
    topics: list = []
    monkeypatch.setattr(resource_push, "notify", topics.append)
    frames: list = []
    inbox = ApprovalsInbox(frames.append, debounce=0.0)
    registry = WaitingRegistry(on_change=inbox.refresh)
    inbox.register(registry)
    return inbox, registry, frames, topics


async def _settle() -> None:
    await asyncio.sleep(0.02)


def test_a_source_item_becomes_a_generic_approvals_item_and_pushes(monkeypatch) -> None:
    inbox, registry, frames, topics = _wired(monkeypatch)
    source = FakeSource()
    registry.add(source)
    item = WaitingItem(kind="thing", id="thing:1", title="a thing", reason="needs_you", target="#somewhere/1")

    async def run() -> list:
        source.set(item)
        await _settle()
        return await inbox.list_items()

    items = asyncio.run(run())
    assert [(i["source"], i["kind"], i["id"], i["title"], i["reason"], i["target"]) ==
            (SOURCE_WAITING, "thing", "thing:1", "a thing", "needs_you", "#somewhere/1") for i in items] == [True]
    assert frames[-1]["count"] == 1 and topics == ["approvals"]


def test_an_item_leaving_a_source_clears_and_pushes(monkeypatch) -> None:
    inbox, registry, frames, topics = _wired(monkeypatch)
    source = FakeSource()
    registry.add(source)

    async def run() -> None:
        source.set(WaitingItem("thing", "thing:1", "a", "r", "#x"))
        await _settle()
        source.set()
        await _settle()

    asyncio.run(run())
    assert frames[-1]["count"] == 0 and topics == ["approvals", "approvals"]
    assert asyncio.run(inbox.list_items()) == []


def test_two_sources_are_listed_together_and_a_broken_source_costs_only_itself(monkeypatch) -> None:
    inbox, registry, _frames, _topics = _wired(monkeypatch)
    good, bad = FakeSource(), FakeSource()
    bad.items = lambda: (_ for _ in ()).throw(ValueError("boom"))  # type: ignore[method-assign]
    registry.add(bad)
    registry.add(good)
    good._items = [WaitingItem("k", "k:1", "t", "r", "#x")]  # noqa: SLF001
    assert asyncio.run(registry.items())[0]["id"] == "k:1"
    assert len(registry.signature()) == 1


def test_an_over_long_title_is_cut_not_dropped(monkeypatch) -> None:
    inbox, registry, _frames, _topics = _wired(monkeypatch)
    source = FakeSource()
    registry.add(source)
    source._items = [WaitingItem("k", "k:1", "t" * 5000, "r", "#x")]  # noqa: SLF001
    items = asyncio.run(inbox.list_items())
    assert len(items) == 1 and len(items[0]["title"]) <= 400
