
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from src.core.timeline.reader_shadow import ReaderShadows
from tests.python.timeline.exposure_helpers import CONV, append, build_index
from tests.python.timeline.fold_fixtures import assistant, result, user
from tests.python.timeline.head_support import stamp_head

NOW_INSTANT = datetime(2026, 11, 1, 10, 30, tzinfo=timezone.utc)


def todo_write(call_id: str, *states: str) -> Dict[str, Any]:
    todos = [{"content": f"item {i}", "activeForm": f"doing {i}", "status": state} for i, state in enumerate(states)]
    return assistant(10, [{"type": "tool_use", "id": call_id, "name": "TodoWrite", "input": {"todos": todos}}])


def tool_call(second: int, call_id: str, name: str, **tool_input: Any) -> Dict[str, Any]:
    return assistant(second, [{"type": "tool_use", "id": call_id, "name": name, "input": tool_input}])


def task_create(second: int, call_id: str, subject: str = "SUBJECTWORDS") -> Dict[str, Any]:
    return tool_call(second, call_id, "TaskCreate", subject=subject, activeForm="ACTIVEFORMWORDS")


def created(second: int, call_id: str, task_id: str) -> Dict[str, Any]:
    return user(second, [{"type": "tool_result", "tool_use_id": call_id, "content": f"Task #{task_id} created successfully"}],
                toolUseResult={"task": {"id": task_id}})


def task_update(second: int, call_id: str, task_id: str, status: str) -> Dict[str, Any]:
    return tool_call(second, call_id, "TaskUpdate", taskId=task_id, status=status)


def incremental_records(*steps: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = [user(0, "prompt", origin={"kind": "human"}, promptSource="typed")]
    for at, step in enumerate(steps):
        kind, _, rest = step.partition(":")
        second, call_id = 10 + at * 3, f"c{at}"
        if kind == "create":
            records += [task_create(second, call_id), created(second + 1, call_id, rest)]
        elif kind == "update":
            task_id, status = rest.split(":")
            records += [task_update(second, call_id, task_id, status), result(second + 1, call_id)]
        else:
            records += [todo_write(call_id, *rest.split(",")), result(second + 1, call_id)]
    return records + [assistant(200, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]


def refused(second: int, call_id: str) -> Dict[str, Any]:
    return user(second, [{"type": "tool_result", "tool_use_id": call_id, "content": "refused", "is_error": True}], toolUseResult="refused")


def tasks_records(*, final: str = "write") -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = [user(0, "prompt", origin={"kind": "human"}, promptSource="typed")]
    if final == "none":
        return records + [assistant(2, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]
    records += [todo_write("t1", "completed", "in_progress", "pending"), result(11, "t1")]
    if final == "update":
        records += [tool_call(12, "t2", "TaskUpdate", taskId="3", status="completed"), result(13, "t2")]
    return records + [assistant(20, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]


def timers_records(wakeups: int = 2) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = [user(0, "prompt", origin={"kind": "human"}, promptSource="typed")]
    for n in range(wakeups):
        records += [tool_call(10 + n, f"w{n}", "ScheduleWakeup", delaySeconds=60, prompt="again", reason="poll"), result(10 + n, f"w{n}")]
    records += [tool_call(30, "cr1", "CronCreate", cron="*/5 * * * *", prompt="tick", recurring=True), result(31, "cr1", id="abcd1234"),
                tool_call(32, "cd1", "CronDelete", id="abcd1234"), result(33, "cd1"),
                tool_call(40, "sl1", "Bash", command="sleep 30 && echo done", run_in_background=True), result(41, "sl1"),
                assistant(50, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]
    return records


def build(tmp_path: Path, records: List[Dict[str, Any]], head: int = 0, fork: bool = False) -> Tuple[Path, Path]:
    parent = tmp_path / "projects" / "proj" / f"{CONV}.jsonl"
    append(parent, stamp_head(records, head, CONV, fork) if head else records)
    state = tmp_path / "state"
    build_index(state, parent)
    return state, parent


def shadows(tmp_path: Path, enabled: bool = True) -> ReaderShadows:
    return ReaderShadows(enabled=lambda: enabled, store_path=lambda: tmp_path / "shadows.json", every=0.0)


__all__ = ["CONV", "NOW_INSTANT", "build", "created", "incremental_records", "refused", "shadows", "task_create", "task_update", "tasks_records",
           "timers_records", "tool_call", "todo_write"]
