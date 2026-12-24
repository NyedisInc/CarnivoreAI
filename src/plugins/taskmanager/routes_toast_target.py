
from __future__ import annotations

from typing import Any, Dict

from src.plugins.taskmanager import question_toasts, service
from src.plugins.taskmanager.routes_common import Ctx, router, run_store
from src.plugins.taskmanager.rules import TaskManagerNotFound
from src.plugins.sdk import CplugContext


@router.get("/question-toasts/{toast_id}")
async def question_toast_target(toast_id: str, ctx: CplugContext = Ctx) -> Dict[str, Any]:
    """The task a question toast belongs to. Output: {list, item, message}. 404 ``task_manager_not_found`` for an unknown toast or a gone task."""

    def read() -> Dict[str, Any]:
        target = question_toasts.target_of(toast_id)
        if target is None:
            raise TaskManagerNotFound("no open Task Manager question toast has that id")
        item_id, message_id = target
        found = service.store(ctx).items_by_id([item_id]).get(item_id)
        if found is None:
            raise TaskManagerNotFound(f"no Task Manager item {item_id}")
        return {"list": found["list"], "item": item_id, "message": message_id}

    return await run_store(read)
