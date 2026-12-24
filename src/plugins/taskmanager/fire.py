
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List, Optional

import structlog
from fastapi import HTTPException

from src.plugins.sdk import session_bring_up, start_approval
from src.plugins.taskmanager import held, item_owner, service, send_wake, sending
from src.plugins.taskmanager.roles import tag_send
from src.plugins.taskmanager.roles.store import RoleStore
from src.plugins.taskmanager.rules import ALL_LIST, APPROVED_STATES
from src.plugins.sdk import CplugContext

logger = structlog.get_logger()

LEAD = "a scheduled swarm came due"
QUOTE_CHARS = 80


class FireFailed(Exception):
    pass


async def _run(call: Callable[[], Any]) -> Any:
    return await asyncio.to_thread(call)


def lead_line(item: Dict[str, Any]) -> str:
    armer = item.get("armed_by")
    words = ((item.get("title") if armer else "") or item.get("text") or item.get("title") or "").strip().replace("\n", " ")
    quoted = words if len(words) <= QUOTE_CHARS else words[:QUOTE_CHARS - 1].rstrip() + "..."
    said = f" (written or scheduled by the agent {armer}, not by the owner)" if armer else ""
    return f'{LEAD}{said}: item {item["id"]}, "{quoted}". '


async def bring_up(ctx: CplugContext, list_key: str, start: bool = True) -> Optional[str]:
    if list_key == ALL_LIST:
        raise FireFailed("the shared list has no running agent session to send to, and no project to start one in")
    try:
        ready = await (service.bring_up_session if start else service.wake_project_session)(ctx, list_key)
    except session_bring_up.RestoreOfferOpen:
        raise
    except session_bring_up.BringUpFailed as exc:
        cause = exc.__cause__
        if isinstance(cause, HTTPException):
            raise FireFailed(f"could not start a session: {held.refusal_reason(cause)}") from cause
        raise FireFailed(str(exc)) from exc
    logger.info("task_manager_scheduled_brought_up", list=list_key, session_id=ready)
    return ready


def ask_to_start(ctx: CplugContext, item: Dict[str, Any], project: str) -> str:
    armer, item_id = item["armed_by"], item["id"]

    async def run() -> str:
        store = service.store(ctx)
        now = await _run(lambda: store.item(item_id))
        if now["state"] in APPROVED_STATES or (now["title"], now["text"]) != (item["title"], item["text"]):
            raise FireFailed("the task changed or was closed since you were asked, so nothing was started")
        outcome = await deliver(ctx, {**item, "start_ok": True})
        await _run(lambda: store.clear_trigger_error(item_id))
        return outcome

    start_approval.ask("taskmanager", f"start a new session in {project} for task {item_id}, scheduled by the agent {armer}",
                        {"project": project, "task": item_id, "agent": armer, "title": item["title"], "text": item["text"]}, run, f"task:{item_id}")
    return f"not sent: the agent {armer} scheduled this and the project has no session to take it, so starting one waits for your approval"


def pick_target(ctx: CplugContext, rows: List[dict], list_key: str) -> Optional[str]:
    own = [r for r in rows if not r.get("elsewhere")]
    if not own:
        return None
    choice = service.send_choice(ctx, rows, list_key)
    return choice["default"] or own[0]["id"]


def hold_for_offer(ctx: CplugContext, item: Dict[str, Any]) -> str:
    key = item["list"]
    busy = HTTPException(status_code=409, detail={"code": session_bring_up.RestoreOfferOpen.code,
                                                   "detail": "a reopen offer lists a session of this project"})

    async def retry() -> Any:
        if int(key) in session_bring_up.offer_holds_projects():
            raise busy
        return await deliver(ctx, item)

    held.hold(ctx, key, "", None, busy, retry)
    logger.info("task_manager_scheduled_held_for_offer", item=item["id"], list=key)
    return sending.HELD


def say_where(ctx: CplugContext, item_id: int, list_key: str, rows: List[dict], target: str, tag: str = "") -> None:
    row = next((r for r in rows if r["id"] == target), None)
    if row is None:
        return
    lead_key = RoleStore(service.store(ctx)).seat(list_key).lead_key if list_key.isdigit() else ""
    service.store(ctx).record_wake_target(item_id, row["label"], bool(lead_key) and row["key"] == lead_key, bool(tag) and row["key"] != tag)


async def deliver(ctx: CplugContext, item: Dict[str, Any]) -> str:
    key = item["list"]
    name = (await _run(lambda: service.project_names(ctx))).get(key)
    rows = await service.candidate_rows(ctx, key)
    tag = (await _run(lambda: service.store(ctx).item(item["id"])))[item_owner.TAG_COLUMN]
    target, extra = await tag_send.item_target(ctx, _run, key, item["id"], rows)
    if target is None:
        rows = await send_wake.rows_with_lead(ctx, _run, key, rows) if key.isdigit() else rows
        target = await _run(lambda: pick_target(ctx, rows, key))
    rows = rows + extra
    if target is None:
        waits = bool(item.get("armed_by")) and not item.get("start_ok") and start_approval.needed()
        try:
            target = await bring_up(ctx, key, start=False) if waits else await bring_up(ctx, key)
        except session_bring_up.RestoreOfferOpen:
            return hold_for_offer(ctx, item)
        if target is None:
            raise FireFailed(ask_to_start(ctx, item, name or f"project {key}"))
        rows = await service.candidate_rows(ctx, key)
    reason = "scheduled"
    try:
        await sending.paste_send(ctx, _run, key, name, rows, target, reason, aggregate=False, lead=lead_line(item))
    except HTTPException as exc:
        outcome = sending.held_or_refused(ctx, _run, key, name, rows, target, reason, exc, lead=lead_line(item))
        if outcome["status"] != sending.HELD:
            raise FireFailed(f"not sent: {outcome['reason']}") from exc
        return sending.HELD
    held.clear(ctx, key)
    await _run(lambda: say_where(ctx, item["id"], key, rows, target, tag))
    logger.info("task_manager_scheduled_told", item=item["id"], list=key, target=target)
    return sending.SENT
