
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

import structlog
from fastapi.concurrency import run_in_threadpool

from src.core.sessions_data import build as builder
from src.core.sessions_data import sources
from src.core.sessions_data.model import SessionsDataAnswer

logger = structlog.get_logger()

CACHE_SECONDS = 5.0


class _Cache:

    answer: Optional[SessionsDataAnswer] = None
    at: float = 0.0
    lock: Optional[asyncio.Lock] = None


def _raw_rows() -> Dict[str, Mapping[str, Any]]:
    from src.api.session_records_routes import read_stored_rows  # noqa: PLC0415
    from src.config import settings  # noqa: PLC0415
    from src.core.db import DatastoreUnreadableError, db_path_for  # noqa: PLC0415

    try:
        return {str(r["session_uuid"]): r for r in read_stored_rows(db_path_for(settings.get_state_dir()), True) if r.get("session_uuid")}
    except DatastoreUnreadableError as exc:
        logger.warning("sessions_data_raw_rows_unreadable", error=str(exc)[:200])
        return {}


def _gather_blocking() -> Dict[str, Any]:
    agents, projects = sources.read_db()
    save, note = sources.read_save()
    return {"raw_rows": _raw_rows(), "save": save, "agents": agents, "projects": projects, "save_reason": note}


async def _make(app_state: Any) -> SessionsDataAnswer:
    from src.api.session_records_routes import stored_record_rows  # noqa: PLC0415

    records = await stored_record_rows(app_state, include_automated=True)
    gathered = await run_in_threadpool(_gather_blocking)
    return await run_in_threadpool(lambda: builder.build(records, now=datetime.now(timezone.utc), **gathered))


async def get_answer(app_state: Any, *, fresh: bool = False) -> SessionsDataAnswer:
    if _Cache.lock is None:
        _Cache.lock = asyncio.Lock()
    async with _Cache.lock:
        if not fresh and _Cache.answer is not None and time.monotonic() - _Cache.at < CACHE_SECONDS:
            return _Cache.answer
        _Cache.answer = await _make(app_state)
        _Cache.at = time.monotonic()
        return _Cache.answer


def reset_cache() -> None:
    _Cache.answer = None
    _Cache.at = 0.0
    _Cache.lock = None
