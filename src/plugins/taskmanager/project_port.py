
from __future__ import annotations

from typing import Any, Dict, Optional

import structlog

from src.plugins.taskmanager import groups as groups_mod, service
from src.plugins.taskmanager import rules
from src.plugins.taskmanager.rules import JOE, TaskManagerNotFound
from src.plugins.sdk import CplugContext, ports
from src.plugins.sdk.project_lists import NAME

logger = structlog.get_logger()


class ProjectListsPort:

    def __init__(self, ctx: CplugContext) -> None:
        self._ctx = ctx

    def clear(self, project_id: int) -> Dict[str, Any]:
        key = str(project_id)
        store = service.store(self._ctx)
        writer = groups_mod.GroupWriter(store)
        items = 0
        for item_id in store.live_item_ids(key):
            try:
                store.delete(item_id, actor=JOE, reason="its project was deleted")
                items += 1
            except TaskManagerNotFound:
                continue
        removed = 0
        for group_id in store.live_group_ids(key):
            try:
                writer.remove(group_id, actor=JOE)
                removed += 1
            except TaskManagerNotFound:
                continue
        logger.info("task_manager_project_list_cleared", list=key, items=items, groups=removed)
        return {"list": key, "items": items, "groups": removed}

    def note_cross_project_create(self, caller_key: str, project_name: str, new_session_label: str) -> Optional[int]:
        store = service.store(self._ctx)
        mine = sorted(item for item, _list, claimant in store.working_claims() if claimant == caller_key)
        if not mine:
            return None
        text = f"started a session in another project: {project_name} ({new_session_label or 'unnamed'})"
        try:
            store.post(mine[-1], text, actor=rules.CLAUDE, kind="info", author_key=rules.CARNIVORE_KEY)
        except TaskManagerNotFound:
            return None
        logger.info("task_manager_cross_project_create_noted", item=mine[-1], project=project_name)
        return mine[-1]


def register(ctx: CplugContext) -> None:
    ports.register(NAME, ProjectListsPort(ctx))


def unregister() -> None:
    ports.unregister(NAME)
