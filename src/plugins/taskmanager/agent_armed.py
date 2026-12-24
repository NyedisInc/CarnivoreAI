
from __future__ import annotations

import contextvars
import sqlite3
from typing import Any

PREFIX = "agent_armed:"
MAX_NAME = 80

_ARMER: "contextvars.ContextVar[str]" = contextvars.ContextVar("task_manager_armer", default="")


def acting_armer() -> str:
    return _ARMER.get()


def bind(name: str) -> "contextvars.Token[str]":
    return _ARMER.set("".join(c for c in name if c.isprintable())[:MAX_NAME])


def unbind(token: "contextvars.Token[str]") -> None:
    _ARMER.reset(token)


async def name_of(ctx: Any, caller: Any) -> str:
    from src.plugins.taskmanager.roles.service import is_swarm_body  # noqa: PLC0415

    if caller.proxied_agent_id:
        return ""
    if not caller.from_token and await is_swarm_body(ctx, caller.current_session_id):
        return ""
    return caller.token_name or caller.tmux_name or "unnamed"


def record(conn: sqlite3.Connection, item_id: int, name: str, now: float) -> None:
    prefix = f"{PREFIX}{item_id}:"
    conn.execute("DELETE FROM work_meta WHERE k >= ? AND k < ?", (prefix, f"{PREFIX}{item_id};"))
    if name:
        conn.execute("INSERT INTO work_meta (k, v) VALUES (?, ?)", (prefix + name, int(now)))


def armed_by(conn: sqlite3.Connection, item_id: int) -> str:
    prefix = f"{PREFIX}{item_id}:"
    row = conn.execute("SELECT k FROM work_meta WHERE k >= ? AND k < ?", (prefix, f"{PREFIX}{item_id};")).fetchone()
    return row[0][len(prefix):] if row else ""


def rewrote(conn: sqlite3.Connection, item_id: int, now: float) -> None:
    name = acting_armer()
    if name and conn.execute("SELECT 1 FROM work_item_triggers WHERE item_id = ? AND fired_at IS NULL", (item_id,)).fetchone():
        record(conn, item_id, name, now)
