
from __future__ import annotations

from contextlib import closing
from typing import Any, Dict

from src.plugins.taskmanager import service, waits_history
from src.plugins.taskmanager.routes_common import Ctx, router, run_store
from src.plugins.taskmanager.rules import TaskManagerNotFound
from src.plugins.sdk import CplugContext


@router.get("/items/{item_id}/waits")
async def item_waits(item_id: int, ctx: CplugContext = Ctx) -> Dict[str, Any]:
    """Every wait and blocker of one item. Output: {item, waits, blockers}. 404 ``task_manager_not_found`` for an id that never existed."""
    store = service.store(ctx)

    def read() -> Dict[str, Any]:
        with closing(store._read_connection()) as conn:
            if conn.execute("SELECT 1 FROM work_items WHERE id = ?", (item_id,)).fetchone() is None:
                raise TaskManagerNotFound(f"no Task Manager item {item_id}")
            return waits_history.history_of(conn, item_id)

    return await run_store(read)
