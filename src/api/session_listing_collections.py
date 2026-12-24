
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from src.api import peer_auth
from src.core.attention import light_paint
from src.core.listing_push import raw_lights
from src.core.listing_push.pass_timing import absorb, lap
from src.api.session_attach_routes import attachable_rows
from src.api.session_companion_routes import companion_infos
from src.api.session_crud_routes import build_owner_listing
from src.api.session_recent_routes import recent_response
from src.api.session_records_routes import stored_record_rows
from src.api.session_sleep_routes import ASLEEP_CACHE, asleep_record_rows
from src.core.federation import peer_listing
from src.core.listing_push.publisher import Collection, CollectionResult
from src.core.session_sleep import is_asleep, is_closed

LIVE_NAMES = "live_tmux_names"
LIVE_INFOS_KEY = "live_infos"
WAKE_SHARED_KEY = "asleep_wake_shared"

ASLEEP_SENT = "asleep_sent"


async def _dump(models: List[Any]) -> List[Dict[str, Any]]:
    rows = await asyncio.to_thread(lambda: [m.model_dump(mode="json") for m in models])
    lap("to_json")
    return rows


def _failure(exc: HTTPException) -> CollectionResult:
    return CollectionResult(ok=False, status=exc.status_code, detail=exc.detail)


def _names(context: Dict[str, Any]) -> set:
    return context.setdefault(LIVE_NAMES, set())


async def build_list(app_state: Any, context: Dict[str, Any]) -> CollectionResult:
    infos = await build_owner_listing(app_state)
    absorb("list")
    infos = await peer_listing.for_caller(infos, is_peer=False, open_db=peer_auth.open_db)
    lap("linked_computers")
    raw_lights.remember(infos)
    rows = await _dump(light_paint.for_browser(infos))
    _names(context).update(r.get("tmux_session") for r in rows if r.get("tmux_session"))
    context[LIVE_INFOS_KEY] = infos
    return CollectionResult(rows=rows)


async def build_attachable(app_state: Any, context: Dict[str, Any]) -> CollectionResult:
    try:
        rows = await asyncio.to_thread(attachable_rows, app_state.session_manager, getattr(app_state, "run_service", None))
    except HTTPException as exc:
        return _failure(exc)
    lap("tmux")
    rows = [dict(row) for row in rows]
    _names(context).update(r.get("name") for r in rows if r.get("name"))
    return CollectionResult(rows=rows)


def running_join_row(row: dict, live_names: set) -> bool:
    if row.get("lifecycle") != "stopped":
        return True
    if is_asleep(row) or is_closed(row):
        return True
    return bool(row.get("tmux_name")) and row.get("tmux_name") in live_names


async def build_records(app_state: Any, context: Dict[str, Any]) -> CollectionResult:
    live = set(_names(context))
    sent = context.get(ASLEEP_SENT, set())

    def keep(row: dict) -> bool:
        if str(row.get("session_uuid")) in sent and is_asleep(row):
            return False
        return running_join_row(row, live)

    try:
        records = await stored_record_rows(app_state, keep=keep, infos=context.get(LIVE_INFOS_KEY),
                                           wake_shared=context.setdefault(WAKE_SHARED_KEY, {}))
    except HTTPException as exc:
        return _failure(exc)
    return CollectionResult(rows=await _dump(records))


async def build_asleep(app_state: Any, context: Dict[str, Any]) -> CollectionResult:
    ASLEEP_CACHE.invalidate()
    try:
        records = await asleep_record_rows(app_state, context.get(LIVE_INFOS_KEY), context.setdefault(WAKE_SHARED_KEY, {}))
    except HTTPException as exc:
        return _failure(exc)
    absorb("asleep")
    rows = await _dump(records)
    context[ASLEEP_SENT] = {str(row["session_uuid"]) for row in rows if row.get("session_uuid")}
    return CollectionResult(rows=rows)


async def build_companions(app_state: Any, context: Dict[str, Any]) -> CollectionResult:
    infos = await companion_infos(app_state)
    lap("tmux")
    return CollectionResult(rows=await _dump(infos))


async def build_recent(app_state: Any, context: Dict[str, Any]) -> CollectionResult:
    try:
        body = (await _dump([await recent_response(app_state)]))[0]
    except HTTPException as exc:
        return _failure(exc)
    rows = body.pop("sessions", []) or []
    return CollectionResult(rows=rows, meta=body)


def _session_id(row: Dict[str, Any]) -> Optional[str]:
    session = row.get("session") or {}
    return session.get("id") if isinstance(session, dict) else None


def listing_collections(app_state: Any) -> List[Collection]:
    def bind(fn):
        async def run(context: Dict[str, Any]) -> CollectionResult:
            return await fn(app_state, context)
        return run

    return [
        Collection("list", bind(build_list), _session_id, tier=0),
        Collection("attachable", bind(build_attachable), lambda r: r.get("name"), tier=0),
        Collection("companions", bind(build_companions), _session_id, tier=0),
        Collection("recent", bind(build_recent), lambda r: r.get("session_uuid"), tier=0),
        Collection("asleep", bind(build_asleep), lambda r: r.get("session_uuid"), tier=1),
        Collection("records", bind(build_records), lambda r: r.get("session_uuid"), tier=2),
    ]
