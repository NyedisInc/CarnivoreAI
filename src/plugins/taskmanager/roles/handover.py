
from __future__ import annotations

import asyncio
from typing import List, Optional

import structlog

from src.plugins.taskmanager import service
from src.plugins.taskmanager.roles import service as roles_service, set_lead
from src.plugins.taskmanager.roles.store import RoleStore
from src.plugins.sdk import CplugContext

logger = structlog.get_logger()


async def holds_lead(ctx: CplugContext, session_key: str) -> bool:
    seats = await asyncio.to_thread(RoleStore(service.store(ctx)).seats)
    return any(seat.lead_key == session_key for seat in seats.values())


async def hand_over(ctx: CplugContext, archived_key: str, ranked: List[str]) -> Optional[str]:
    seats = await asyncio.to_thread(RoleStore(service.store(ctx)).seats)
    held = [k for k, seat in seats.items() if seat.lead_key == archived_key]
    if not held:
        return None
    roster = await roles_service.measure(ctx)
    seated: Optional[str] = None
    for list_key in held:
        if list_key in roster.project_agents:
            continue
        standing = roster.live_keys(list_key) | roster.asleep_keys(list_key)
        heir = next((k for k in ranked if k != archived_key and k in standing), None)
        if heir is None:
            continue
        try:
            await set_lead.set_lead(ctx, list_key, heir, seat_only=True)
        except set_lead.LeadRefused as exc:
            logger.warning("task_manager_lead_handover_refused", list=list_key, error=str(exc)[:200])
            continue
        logger.info("task_manager_lead_handed_over", list=list_key, to=heir)
        seated = heir
    return seated
