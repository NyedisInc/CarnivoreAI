
from __future__ import annotations

import asyncio
from typing import List, Optional

from src.core import resource_push
from src.core.approvals.inbox import ApprovalsInbox
from src.core.approvals.plugin_approvals import KIND_PLUGIN_APPROVAL, PluginApprovalSource, plugin_id_of
from src.core.approvals.waiting_sources import SOURCE_WAITING, WaitingRegistry
from src.core.plugin_health import model
from src.core.plugin_health.model import HealthReport, HealthRow


def _row(id: str, word: str, reason: Optional[str], kind: str = model.KIND_PLUGIN) -> HealthRow:
    return HealthRow(id=id, kind=kind, source=model.SOURCE_CATALOG, word=word, reason=reason)


async def _rebuilt(provider: PluginApprovalSource) -> None:
    await provider.recompute()
    await asyncio.sleep(0.02)


def _report(*rows: HealthRow) -> HealthReport:
    return HealthReport(rows=list(rows))


def _wired(monkeypatch, reports: List[HealthReport]):
    topics: list = []
    monkeypatch.setattr(resource_push, "notify", topics.append)
    frames: list = []
    inbox = ApprovalsInbox(frames.append, debounce=0.0)
    registry = WaitingRegistry(on_change=inbox.refresh)
    inbox.register(registry)
    provider = PluginApprovalSource(lambda: reports[-1])
    registry.add(provider)
    return inbox, provider, frames, topics


def test_code_changed_plugin_is_listed_and_a_held_one_is_not(monkeypatch) -> None:
    reports = [_report(
        _row("carnivore/flow", model.WORD_NEEDS_APPROVAL, model.REASON_CODE_CHANGED),
        _row("carnivore/broken", model.WORD_HELD, model.REASON_CRASHED),
        _row("carnivore/fresh", model.WORD_NEEDS_APPROVAL, model.REASON_NEW_INSTALL),
        _row("some-claude-plugin", model.WORD_NEEDS_APPROVAL, model.REASON_CHANGED_ON_DISK, model.KIND_CLAUDE_CODE_PLUGIN),
        _row("beast", model.WORD_NEEDS_APPROVAL, model.REASON_GRANT_WAITING, model.KIND_FEATURE),
        _row("calm", model.WORD_ON, None),
    )]
    inbox, provider, frames, _topics = _wired(monkeypatch, reports)
    asyncio.run(_rebuilt(provider))
    items = asyncio.run(inbox.list_items())
    assert sorted(i["title"] for i in items) == ["beast", "flow"]
    flow = next(i for i in items if i["title"] == "flow")
    assert flow["source"] == SOURCE_WAITING and flow["kind"] == KIND_PLUGIN_APPROVAL and flow["reason"] == model.REASON_CODE_CHANGED
    assert flow["target"] == "#plugins/flow/permissions"
    assert next(i for i in items if i["title"] == "beast")["target"] == "#settings/features/beast"
    assert frames[-1]["count"] == 2


def test_a_plugin_leaving_needs_approval_clears_its_item_and_pushes(monkeypatch) -> None:
    reports = [_report(_row("carnivore/flow", model.WORD_NEEDS_APPROVAL, model.REASON_GRANT_WAITING))]
    inbox, provider, frames, topics = _wired(monkeypatch, reports)
    asyncio.run(_rebuilt(provider))
    assert topics == ["approvals"] and frames[-1]["count"] == 1
    reports.append(_report(_row("carnivore/flow", model.WORD_ON, None)))
    asyncio.run(_rebuilt(provider))
    assert topics == ["approvals", "approvals"] and frames[-1]["count"] == 0
    assert asyncio.run(inbox.list_items()) == []


def test_naming_the_cplugs_topic_rebuilds_the_list(monkeypatch) -> None:
    reports = [_report()]
    inbox, provider, frames, _topics = _wired(monkeypatch, reports)
    asyncio.run(_rebuilt(provider))
    assert frames == []
    reports.append(_report(_row("carnivore/flow", model.WORD_NEEDS_APPROVAL, model.REASON_CODE_CHANGED)))

    async def run() -> None:
        provider.on_plugins_changed()
        await provider.settled()
        await asyncio.sleep(0.02)

    asyncio.run(run())
    assert frames[-1]["count"] == 1


def test_a_report_that_cannot_be_built_keeps_the_last_list(monkeypatch) -> None:
    reports = [_report(_row("carnivore/flow", model.WORD_NEEDS_APPROVAL, model.REASON_CODE_CHANGED))]
    inbox, provider, frames, _topics = _wired(monkeypatch, reports)
    asyncio.run(_rebuilt(provider))
    provider._build = lambda: None  # noqa: SLF001
    asyncio.run(_rebuilt(provider))
    assert len(asyncio.run(inbox.list_items())) == 1


def test_plugin_id_is_the_name_after_the_catalog_publisher() -> None:
    assert plugin_id_of(_row("carnivore/flow", model.WORD_ON, None)) == "flow"
    assert plugin_id_of(_row("beast", model.WORD_ON, None, model.KIND_FEATURE)) == "beast"


def test_register_follows_the_cplugs_topic_and_reads_the_apps_host(monkeypatch) -> None:
    from types import SimpleNamespace

    from src.core.approvals import plugin_approvals

    listeners: list = []
    monkeypatch.setattr(resource_push, "add_topic_listener", lambda topic, fn: listeners.append((topic, fn)))
    registry = WaitingRegistry(on_change=lambda: None)
    assert plugin_approvals.register(registry, None) is None
    provider = plugin_approvals.register(registry, SimpleNamespace())
    assert provider is not None and listeners == [("cplugs", provider.on_plugins_changed)]
    asyncio.run(provider.recompute())
    assert registry.signature() == frozenset()
