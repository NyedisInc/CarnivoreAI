
from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import structlog

from src.core.timeline import index_read, shadow_common
from src.core.timeline.extract_todo import STATUS_NEW, TODO_STATES
from src.core.timeline.reader_shadow import SHADOWS, Answer, KnownBugs, ReaderShadows
from src.core.timeline.shadow_worker import WORKER, ShadowWorker

logger = structlog.get_logger(__name__)

CONSUMER: str = "session_tasks"
FIELD_STATUS: str = "status"
STATUS_DELETED: str = "deleted"
STATE_PENDING: str = "pending"
KNOWN = KnownBugs()
EXCLUDE_TRIMMED, EXCLUDE_CAP = "call_history_trimmed", "over_task_cap"


def _task_cap() -> int:
    from src.core.session_tasks.reader import MAX_TASKS  # noqa: PLC0415

    return MAX_TASKS


def old_answer(items: Iterable[Tuple[str, str]]) -> Dict[str, Dict[str, str]]:
    return {task_id: {FIELD_STATUS: status} for task_id, status in items}


def _state(word: Optional[str]) -> str:
    return word if word in TODO_STATES else STATE_PENDING


def _apply(tasks: Dict[str, str], row: Mapping[str, Any]) -> None:
    if row["whole"]:
        tasks.clear()
        tasks.update({str(at): _state(word) for at, word in enumerate(row["statuses"] or (), start=1)})
    elif row["tool"] == "TaskUpdate":
        task_id = row["task_id"]
        if task_id in tasks and row["status"] == STATUS_DELETED:
            del tasks[task_id]
        elif task_id in tasks and row["status"] is not None:
            tasks[task_id] = _state(row["status"])
    elif row["tool"] == "TaskCreate" and row["status"] == STATUS_NEW:
        tasks[row["task_id"] or str(len(tasks) + 1)] = STATE_PENDING


def _fold_order(rows: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    writes = [row["off"] for row in rows if row["whole"]]
    placed: List[Tuple[int, int, Mapping[str, Any]]] = []
    for at, row in enumerate(reversed(rows)):
        answered = row["tool"] == "TaskCreate" and row.get("res_off") is not None
        if answered and any(row["off"] < write < row["res_off"] for write in writes):
            continue
        placed.append((row["res_off"] if answered else row["off"], at, row))
    return [row for _pos, _at, row in sorted(placed, key=lambda item: item[:2])]


def fold_calls(rows: Sequence[Mapping[str, Any]], cap: int, row_limit: int) -> Tuple[Optional[Dict[str, Dict[str, str]]], Optional[str]]:
    newest_whole = next((at for at, row in enumerate(rows) if row["whole"]), None)
    if newest_whole is None and len(rows) >= row_limit:
        return None, EXCLUDE_TRIMMED
    if newest_whole is not None and int(rows[newest_whole]["items"] or 0) > cap:
        return None, EXCLUDE_CAP
    tasks: Dict[str, str] = {}
    for row in _fold_order(rows):
        _apply(tasks, row)
    return old_answer(list(tasks.items())[:cap]), None


def compare(shadows: ReaderShadows, conv: str, old: Answer, rows: Sequence[Mapping[str, Any]], cap: int,
            row_limit: int = index_read.MAX_CALL_ROWS) -> None:
    new, excluded = fold_calls(rows, cap, row_limit)
    if new is None:
        shadows.exclude(CONSUMER, excluded or EXCLUDE_TRIMMED)
    else:
        shadows.observe(CONSUMER, conv, old, new, KNOWN)


def begin(path: Path, *, shadows: ReaderShadows = SHADOWS) -> Optional[int]:
    return shadow_common.begin(shadows, CONSUMER, path.stem, path)


def submit(path: Path, items: Optional[Iterable[Any]], size: Optional[int], *, state_dir: Optional[Path] = None,
           shadows: ReaderShadows = SHADOWS, worker: ShadowWorker = WORKER) -> None:
    if size is None:
        return
    old = old_answer((item.id, item.status) for item in items or ())
    shadow_common.hand_off(shadows, worker, CONSUMER, partial(observe, path, old, size, state_dir=state_dir, shadows=shadows))


def observe(path: Path, old: Answer, size: int, *, state_dir: Optional[Path] = None, shadows: ReaderShadows = SHADOWS) -> None:
    try:
        if not shadows.enabled():
            return
        state, conv = shadow_common.state_dir_of(state_dir), path.stem
        if not shadow_common.at_rest(shadows, CONSUMER, conv, path, size, state):
            return
        rows = index_read.todo_calls(state, conv, include_inherited=True)
        if rows is None:
            shadows.skip(CONSUMER, shadow_common.SKIP_UNINDEXED)
        elif not shadow_common.still_at(path, size):
            shadows.skip(CONSUMER, shadow_common.SKIP_MOVED)
        else:
            compare(shadows, conv, old, rows, _task_cap())
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        logger.error("timeline_tasks_shadow_bug", error=type(exc).__name__, exc_info=True)


def unreadable(path: Path, *, shadows: ReaderShadows = SHADOWS) -> None:
    if shadows.due(CONSUMER, f"{path.stem}:unreadable"):
        shadows.exclude(CONSUMER, shadow_common.EXCLUDE_UNREADABLE)
