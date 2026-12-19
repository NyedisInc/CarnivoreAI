
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional

from src.core.timeline import prompts
from src.core.timeline.context import LineScope
from src.core.timeline.identifiers import ident
from src.core.timeline.model import Kind

TODO_TOOLS: Mapping[str, str] = {"TodoWrite": "write", "TaskCreate": "create", "TaskUpdate": "update"}
TODO_STATES = ("pending", "in_progress", "completed")
OP_CREATED, STATUS_NEW = "created", "pending"
STATUS_UNKNOWN: str = "unknown"
MAX_STATUSES: int = 200
CREATED_RE = re.compile(r"Task #(\w+)")


def _task_id(value: Any) -> Optional[str]:
    return ident(str(value)) if isinstance(value, (str, int)) and not isinstance(value, bool) else None


def todo_call_data(name: str, tool_input: Mapping[str, Any]) -> Dict[str, Any]:
    items = tool_input.get("todos") if isinstance(tool_input.get("todos"), list) else []
    states = [item.get("status") for item in items if isinstance(item, dict)]
    count = len(states) if name == "TodoWrite" else 1
    data: Dict[str, Any] = {"op": TODO_TOOLS[name], "count": count,
                            **{state: states.count(state) for state in TODO_STATES if state in states}}
    if name == "TodoWrite" and states:
        data["statuses"] = [ident(state) or STATUS_UNKNOWN for state in states[:MAX_STATUSES]]
    if name == "TaskUpdate":
        status = tool_input.get("status")
        data["task_id"], data["status"] = _task_id(tool_input.get("taskId")), ident(status)
    return data


def _created_id(record: Mapping[str, Any], block: Mapping[str, Any]) -> Optional[str]:
    result = record.get("toolUseResult")
    made = result.get("task") if isinstance(result, dict) else None
    if isinstance(made, dict) and made.get("id") is not None:
        return _task_id(made["id"])
    content = block.get("content")
    found = CREATED_RE.search(prompts.text_of(content) or json.dumps(content))
    return ident(found.group(1)) if found else None


def created_events(scope: LineScope, blocks: List[Mapping[str, Any]]) -> None:
    for block in blocks:
        ref = scope.ctx.tools.get(ident(block.get("tool_use_id")) or "")
        if ref and ref.name == "TaskCreate" and block.get("is_error") is not True:
            scope.emit(Kind.TODO, {"op": OP_CREATED, "task_id": _created_id(scope.record, block), "status": STATUS_NEW},
                       parent=ref.call_id)
