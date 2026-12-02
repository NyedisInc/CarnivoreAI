
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List, Optional

import structlog

from src.core import resource_push
from src.core.approvals.waiting_sources import WaitingItem, WaitingRegistry
from src.core.plugin_health import model
from src.core.plugin_health.model import HealthReport, HealthRow

logger = structlog.get_logger()

KIND_PLUGIN_APPROVAL: str = "plugin_approval"
COUNTED_REASONS = frozenset({model.REASON_CODE_CHANGED, model.REASON_GRANT_WAITING})
COUNTED_KINDS = frozenset({model.KIND_FEATURE, model.KIND_PLUGIN})
CPLUGS_TOPIC: str = "cplugs"
REVIEW_LINK: str = "#plugins/{}/permissions"
FEATURE_LINK: str = "#settings/features/{}"


def review_link(row: HealthRow, plugin_id: str) -> str:
    return (FEATURE_LINK if row.kind == model.KIND_FEATURE else REVIEW_LINK).format(plugin_id)


def plugin_id_of(row: HealthRow) -> str:
    return row.id.partition("/")[2] if row.kind == model.KIND_PLUGIN and "/" in row.id else row.id


def pending_rows(report: HealthReport) -> List[HealthRow]:
    return [r for r in report.rows if r.word == model.WORD_NEEDS_APPROVAL and r.reason in COUNTED_REASONS and r.kind in COUNTED_KINDS]


class PluginApprovalSource:

    name = "plugin_approval"

    def __init__(self, build: Callable[[], Optional[HealthReport]]) -> None:
        self._build = build
        self._changed: Callable[[], Any] = lambda: None
        self._rows: Dict[str, HealthRow] = {}
        self._task: Optional["asyncio.Task[None]"] = None
        self._again = False

    def bind(self, changed: Callable[[], Any]) -> None:
        self._changed = changed

    def items(self) -> List[WaitingItem]:
        return [WaitingItem(kind=KIND_PLUGIN_APPROVAL, id=f"plg:{pid}", title=pid, reason=str(row.reason), target=review_link(row, pid))
                for pid, row in self._rows.items()]

    async def recompute(self) -> None:
        try:
            report = await asyncio.to_thread(self._build)
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("plugin_approvals_build_failed", error_type=type(exc).__name__)
            return
        if report is None:
            return
        rows = {plugin_id_of(r): r for r in pending_rows(report)}
        moved = {(p, r.reason) for p, r in rows.items()} != {(p, r.reason) for p, r in self._rows.items()}
        self._rows = rows
        if moved:
            self._changed()

    def on_plugins_changed(self) -> None:
        if self._task is not None and not self._task.done():
            self._again = True
            return
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        while True:
            self._again = False
            await self.recompute()
            if not self._again:
                return

    async def settled(self) -> None:
        if self._task is not None:
            await self._task


def register(registry: WaitingRegistry, app_state: Any) -> Optional[PluginApprovalSource]:
    if app_state is None:
        return None

    def build() -> Optional[HealthReport]:
        from src.core.plugin_health.gather import build_report  # noqa: PLC0415
        from src.plugins.host.runtime import Host  # noqa: PLC0415

        host = getattr(app_state, "cplugs_host", None)
        if not isinstance(host, Host):
            return None
        return build_report(host, getattr(app_state, "sidecar_runtime", None))

    source = PluginApprovalSource(build)
    registry.add(source)
    resource_push.add_topic_listener(CPLUGS_TOPIC, source.on_plugins_changed)
    return source
