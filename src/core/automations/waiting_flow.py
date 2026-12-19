
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List

from src.core.automations import models as m
from src.core.automations import notify_policy, scheduler_log, waiting
from src.core.automations.store import AutomationStore


class WaitingMixin:

    store: AutomationStore
    _clock: Callable[[], float]

    def _expired_waiting(self, now: float) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for run in self.store.waiting_runs():
            try:
                if now >= waiting.deadline(run, self.store.get(run["automation_id"])):
                    out.append(run)
            except m.AutomationNotFound:
                continue
        return out

    async def _wait_or_end(self, automation: Dict[str, Any], run: Dict[str, Any], live: List[Dict[str, Any]]) -> str:
        store, now = self.store, self._clock()
        if now < waiting.deadline(run, automation):
            if await asyncio.to_thread(store.mark_waiting, run["run_id"]):
                scheduler_log.write("waiting", automation_id=automation["automation_id"], run_id=run["run_id"], slot_at=run.get("slot_at"))
            return run["run_id"]
        holders = [r for r in live if r["run_id"] != run["run_id"] and r["status"] in (m.RUNNING, m.WAITING)]
        names = [await asyncio.to_thread(self._name_of, r["automation_id"]) for r in holders]
        return await self._end_unplaced(automation, run, [n for n in names if n])

    async def _end_unplaced(self, automation: Dict[str, Any], run: Dict[str, Any], running: List[str]) -> str:
        store = self.store
        alert = waiting.alert_worthy(run, automation) and await asyncio.to_thread(waiting.should_alert, store, run)
        scheduler_log.write("skipped", automation_id=automation["automation_id"], run_id=run["run_id"], reason=m.R_TWO_RUNNING)
        skipped = await asyncio.to_thread(store.finish_skip, run["run_id"], m.R_TWO_RUNNING)
        if alert:
            await asyncio.to_thread(notify_policy.tell_not_run, automation, skipped, float(run["slot_at"]), running, store)
        return skipped

    def _name_of(self, automation_id: str) -> str:
        try:
            return str(self.store.get(automation_id).get("name") or "")
        except m.AutomationNotFound:
            return ""
