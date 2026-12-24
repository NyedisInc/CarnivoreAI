
from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import closing
from typing import Any, Callable, Dict, Optional

import structlog
from fastapi import HTTPException

from src.plugins.sdk import CplugContext
from src.plugins.taskmanager import item_owner, item_tell, retell_rows, service
from src.plugins.taskmanager.roles import port as roles_port, unstick
from src.plugins.taskmanager.rules import TaskManagerError

logger = structlog.get_logger()

RUN_ERRORS = (OSError, RuntimeError, ValueError, LookupError, AttributeError, sqlite3.Error, HTTPException, TaskManagerError)
RETELL_LEAD = "reminder {n} of 3: the owner answered or replied on item {item} and you have not posted or changed it since. read it with task_manager_changes and reply on the item. "


async def _run(call: Callable[[], Any]) -> Any:
    return await asyncio.to_thread(call)


def lead_for(item_id: int, look: int) -> str:
    return RETELL_LEAD.format(n=look, item=item_id)


class RetellRunner:

    def __init__(self, ctx: CplugContext, clock: Callable[[], float] = time.time) -> None:
        self._ctx = ctx
        self._clock = clock

    def _store(self) -> Any:
        return service.store(self._ctx)

    def next_due(self) -> Optional[float]:
        with closing(self._store()._read_connection()) as conn:
            return retell_rows.next_due(conn)

    async def run_pass(self) -> int:
        store, now = self._store(), self._clock()

        def read() -> list:
            with closing(store._read_connection()) as conn:
                return [dict(r) for r in retell_rows.due(conn, now)]

        looked = 0
        for message in await _run(read):
            looked += await self._look(message, now)
        return looked

    async def _look(self, message: Dict[str, Any], now: float) -> int:
        store = self._store()

        def acted() -> bool:
            with closing(store._read_connection()) as conn:
                return retell_rows.agent_acted(conn, message["item_id"], message["id"], message["created_at"])

        if await _run(acted):
            await _run(lambda: self._write(lambda conn: retell_rows.end(conn, message["id"], retell_rows.ACTED)))
            logger.info("task_manager_retell_acted", item=message["item_id"], message=message["id"], looks=message["retell_n"])
            return 0
        claimed = await _run(lambda: self._write(lambda conn: retell_rows.claim(conn, message, now)))
        if claimed is None:
            return 0
        try:
            outcome = await self._tell(message)
        except RUN_ERRORS as exc:
            outcome = f"failed:{type(exc).__name__}"
            logger.warning("task_manager_retell_failed", item=message["item_id"], message=message["id"], error_type=type(exc).__name__, error=str(exc)[:200])
        logger.info("task_manager_retell_look", item=message["item_id"], message=message["id"], look=message["retell_n"], outcome=outcome)
        if claimed == retell_rows.EXHAUSTED:
            logger.warning("task_manager_retell_exhausted", item=message["item_id"], message=message["id"], looks=len(retell_rows.SCHEDULE_S), last_outcome=outcome)
        return 1

    def _write(self, apply: Callable[[sqlite3.Connection], Any]) -> Any:
        with closing(self._store()._connect(True)) as conn, conn:
            return apply(conn)

    async def _tell(self, message: Dict[str, Any]) -> str:
        ctx = roles_port.session_ctx(self._ctx)
        item_id, look = message["item_id"], int(message["retell_n"])
        if look > 0:
            return await item_tell.tell_item(ctx, item_id, lead_for(item_id, look))
        store = service.store(ctx)

        def read() -> Dict[str, Any]:
            with closing(store._read_connection()) as conn:
                return {"untold": retell_rows.untold(conn, item_id)}

        if not (await _run(read))["untold"]:
            return "already_told"
        key = item_owner.route_key(await _run(lambda: store.item(item_id)))
        told = await unstick.send_session(ctx, _run, key, message["list_key"])
        return str(told.get("status"))
