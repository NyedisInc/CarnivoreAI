
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional, Tuple

import structlog

from src.plugins.taskmanager import blockers, service, wait_copy, wait_runner, waits
from src.plugins.taskmanager.rules import CARNIVORE_KEY, OWNER_KEY, TaskManagerForbidden, TaskManagerInvalid
from src.plugins.sdk import CplugContext

logger = structlog.get_logger()

CLEARED, FAILED, SKIPPED = "cleared", "failed", "skipped"
RESULTS = (CLEARED, FAILED, SKIPPED)
MAX_REASON = 300
REFUSED = "no live wait on this task accepts that: the token is wrong, was already used, or the wait has ended"


async def resolve(ctx: CplugContext, item_id: int, result: str, reason: Optional[str] = None, *, token: Optional[str] = None,
                  authed: bool = False, by_agent: bool = False, by: str = "") -> Dict[str, Any]:
    if result not in RESULTS:
        raise TaskManagerInvalid(f"result must be one of {', '.join(RESULTS)}")
    reason = (reason or "").strip()
    if len(reason) > MAX_REASON:
        raise TaskManagerInvalid(f"reason is at most {MAX_REASON} characters")
    store = waits.WaitStore(service.store(ctx))
    wait = await asyncio.to_thread(store.for_item if authed else (lambda i: store.verify(i, token)), item_id)
    if wait is None and authed:
        return await _clear_hold(ctx, item_id, result, reason, by_agent=by_agent, by=by)
    if wait is None:
        logger.debug("task_manager_wait_callback_refused", item=item_id, authed=authed)
        raise TaskManagerForbidden(REFUSED)
    if by_agent and wait["status"] == waits.ESCALATED:
        raise TaskManagerForbidden("the owner has been asked about this wait (push, drop or wait longer); he answers it, an agent cannot end it")
    status, text, detail = _ending(result, reason, wait["waiting_on"] or "the wait")
    item = await wait_runner.finish(ctx, wait, status, text, detail, answer=None if by_agent else result)
    if item is None:
        raise TaskManagerForbidden(REFUSED)
    logger.info("task_manager_wait_callback", item=item_id, result=result, authed=authed)
    return {"ok": True, "item_id": item_id, "result": result, "state": item["state"]}


def _ending(result: str, reason: str, what: str) -> Tuple[str, str, str]:
    if result == CLEARED:
        return waits.CLEARED, wait_copy.cleared(reason or what), wait_runner.CLEARED_DETAIL
    if result == SKIPPED:
        return waits.SKIPPED, wait_copy.skipped(reason or what), wait_runner.SKIPPED_DETAIL
    return waits.FAILED, wait_copy.failed(reason), wait_runner.FAILED_DETAIL


async def _clear_hold(ctx: CplugContext, item_id: int, result: str, reason: str, *, by_agent: bool, by: str) -> Dict[str, Any]:
    _, text, detail = _ending(result, reason, blockers.HOLD_TEXT)
    who = (by or CARNIVORE_KEY) if by_agent else OWNER_KEY
    item = await wait_runner.finish_hold(ctx, item_id, who, text, detail, tell=not by_agent)
    if item is None:
        logger.debug("task_manager_wait_callback_refused", item=item_id, authed=True)
        raise TaskManagerForbidden(REFUSED)
    logger.info("task_manager_hold_resolved", item=item_id, result=result, by_agent=by_agent)
    return {"ok": True, "item_id": item_id, "result": result, "state": item["state"]}
