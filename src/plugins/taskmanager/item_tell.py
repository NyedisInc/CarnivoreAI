
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List, Optional, Tuple

import structlog
from fastapi import HTTPException

from src.plugins.sdk import CplugContext
from src.plugins.taskmanager import fire, item_owner, send_wake, sending, service
from src.plugins.taskmanager.roles import route, tag_send
from src.plugins.taskmanager.rules import SWARM_KEY

logger = structlog.get_logger()

NO_SESSION = "no_session"


async def _run(call: Callable[[], Any]) -> Any:
    return await asyncio.to_thread(call)


async def _owner_target(ctx: CplugContext, item: Dict[str, Any], rows: List[dict]) -> Tuple[Optional[str], List[dict]]:
    owner = item[item_owner.COLUMN]
    if not owner or owner == SWARM_KEY:
        return None, []
    live = item_owner.live_id(owner, rows)
    if live is not None:
        return live, []
    found = await route.resolve(ctx, owner)
    if not found.ready:
        return None, []
    return found.info.session.id, [tag_send.candidate_of(found.info, owner)]


async def tell_item(ctx: CplugContext, item_id: int, lead: str) -> str:
    store = service.store(ctx)
    item = await _run(lambda: store.item(item_id))
    key = item["list"]
    name = (await _run(lambda: service.project_names(ctx))).get(key)
    rows = await service.candidate_rows(ctx, key)
    target, extra = await tag_send.item_target(ctx, _run, key, item_id, rows)
    if target is None:
        target, extra = await _owner_target(ctx, item, rows)
    if target is None:
        rows = await send_wake.rows_with_lead(ctx, _run, key, rows) if key.isdigit() else rows
        target = await _run(lambda: fire.pick_target(ctx, rows, key))
    rows = rows + extra
    if target is None:
        logger.info("task_manager_item_tell_no_session", item=item_id, list=key)
        return NO_SESSION
    try:
        await sending.paste_send(ctx, _run, key, name, rows, target, "item_tell", aggregate=False, lead=lead, items=[item_id], record=False)
    except HTTPException as exc:
        return sending.held_or_refused(ctx, _run, key, name, rows, target, "item_tell", exc, lead=lead, items=[item_id], record=False)["status"]
    logger.info("task_manager_item_told", item=item_id, list=key, target=target)
    return sending.SENT
