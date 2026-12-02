
from __future__ import annotations

import sqlite3
from typing import Any, List, Mapping, Optional, Tuple

import structlog

from src.plugins.sdk import task_manager_seams as seams
from src.plugins.taskmanager import review

logger = structlog.get_logger()


def item_texts(row: Mapping[str, Any]) -> Tuple[str, ...]:
    return tuple(str(row[name] or "") for name in ("text", *review.FIELDS))


def _thread_reader(conn: sqlite3.Connection, item_id: int) -> Any:
    def read() -> Tuple[str, ...]:
        return tuple(str(r["text"] or "") for r in conn.execute("SELECT text FROM work_messages WHERE item_id = ? ORDER BY id", (item_id,)).fetchall())
    return read


def reasons(conn: sqlite3.Connection, row: Mapping[str, Any], *, op: str, state_after: Optional[str],
            written: Tuple[str, ...] = (), texts: Optional[Tuple[str, ...]] = None) -> List[str]:
    guards = seams.write_guards()
    if not guards:
        return []
    item_id = int(row["id"])
    write = seams.WriteCheck(op=op, item_id=item_id, state_before=str(row["state"]), state_after=state_after,
                             texts=texts if texts is not None else item_texts(row), written=written, thread=_thread_reader(conn, item_id))
    found: List[str] = []
    for plugin_id, guard in guards:
        try:
            reason = guard.check(write)
        except seams.GUARD_ERRORS as exc:
            logger.warning("task_manager_write_guard_failed", plugin=plugin_id, op=op, item=item_id, error=type(exc).__name__)
            continue
        if reason:
            found.append(str(reason))
    return found


__all__ = ["item_texts", "reasons"]
