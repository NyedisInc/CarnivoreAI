
from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

import structlog

from src.core.automations import pause, plugin_schedules, wake_schedule
from src.core.db import DatastoreUnreadableError
from src.plugins.sdk import ports, session_wakes

logger = structlog.get_logger()

READ_TIMEOUT_SECONDS: float = 20.0


class WakeScheduleOnLoopError(RuntimeError):
    pass


class WakeScheduleUnreadableError(RuntimeError):
    pass


class WakeScheduledPort:

    def __init__(self, app_state: Any, loop: asyncio.AbstractEventLoop) -> None:
        self._state = app_state
        self._loop = loop

    async def read(self, sessions: Sequence[Tuple[str, Optional[int]]]) -> FrozenSet[str]:
        uuids = [u for u, _p in sessions]
        woken = set()
        store = getattr(self._state, "automation_store", None)
        if store is not None and not pause.is_paused():
            rows = await asyncio.to_thread(store.list_all)
            woken.update(wake_schedule.waking_by_session(rows, uuids))
        wanted: List[Dict[str, Any]] = [{"session_uuid": u, "project_id": p} for u, p in sessions]
        entries = await plugin_schedules.wake_entries(wanted, None, self._state)
        woken.update(u for u, found in entries.items() if found)
        return frozenset(woken)

    def scheduled(self, sessions: Sequence[Tuple[str, Optional[int]]]) -> FrozenSet[str]:
        try:
            on_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            raise WakeScheduleOnLoopError("the wake schedules cannot be read from the event loop")
        future = asyncio.run_coroutine_threadsafe(self.read(sessions), self._loop)
        try:
            return future.result(timeout=READ_TIMEOUT_SECONDS)
        except (sqlite3.Error, DatastoreUnreadableError, plugin_schedules.PluginSchedulesUnreadable) as exc:
            logger.warning("offload_wake_schedules_unreadable", error_type=type(exc).__name__)
            raise WakeScheduleUnreadableError(type(exc).__name__) from exc
        except TimeoutError:
            future.cancel()
            raise


def register(app_state: Any, loop: asyncio.AbstractEventLoop) -> None:
    ports.register(session_wakes.PORT, WakeScheduledPort(app_state, loop))
