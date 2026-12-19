
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from src.plugins.sdk.task_manager_seams import Claims
from src.plugins.taskmanager import rich_ask, structured
from src.plugins.taskmanager.rules import TaskManagerForbidden

SOURCE_PREFIX = "plugin:"
LIST_MAX = 50


class TaskManagerNotClaimed(TaskManagerForbidden):

    code = "task_manager_not_claimed"


def source_of(plugin_id: str) -> str:
    return f"{SOURCE_PREFIX}{plugin_id}"


def command_question(row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    if not rich_ask.is_typed(row["parts"] or ""):
        return None
    form = structured.form_of_row(row)
    if len(form) != 1:
        return None
    question = form[0]
    if question.get("type") != rich_ask.SINGLE or not (question.get("command") or {}).get("text"):
        return None
    return question


def option_ids(question: Mapping[str, Any]) -> List[str]:
    return [str(o["id"]) for o in question.get("options") or ()]


def listed(row: Mapping[str, Any], question: Mapping[str, Any]) -> Dict[str, Any]:
    return {"item_id": int(row["item_id"]), "question_id": int(row["id"]), "command": question["command"]["text"],
            "options": option_ids(question)}


__all__ = ["Claims", "LIST_MAX", "SOURCE_PREFIX", "TaskManagerNotClaimed", "command_question", "listed", "option_ids",
           "source_of"]
