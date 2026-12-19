
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from typing import Any, Dict, List, Optional

import structlog

from src.plugins.sdk import CplugContext, ask_events, ports
from src.plugins.taskmanager import lineage, rules, service
from src.plugins.taskmanager.rules import CLAUDE, JOE, TaskManagerError

logger = structlog.get_logger()

CATEGORY = "terminal_mirror"
CLOSE_DETAIL = "terminal_answered"
ERRORS = (TaskManagerError, sqlite3.Error, OSError, ValueError, RuntimeError)

_unsubscribe: Optional[Any] = None
_pending: set = set()
_keys: Dict[str, str] = {}


def open_cards(store: Any, key: str) -> List[int]:
    with closing(store._read_connection()) as conn:
        return [int(r[0]) for r in conn.execute(
            "SELECT DISTINCT i.id FROM work_items i JOIN work_messages m ON m.item_id = i.id "
            "WHERE i.created_key = ? AND i.deleted = 0 AND i.state != ? AND m.kind = 'question' AND m.category = ? ORDER BY i.id",
            (key, rules.DONE, CATEGORY))]


def post_card(store: Any, list_key: str, key: str, text: str) -> Optional[int]:
    if open_cards(store, key):
        return None
    item = store.add(list_key, text, actor=CLAUDE, kind=rules.QUESTION, created_key=key)
    store.post(item["id"], text, actor=CLAUDE, kind=rules.QUESTION, author_key=key, category=CATEGORY)
    return int(item["id"])


def close_cards(store: Any, key: str) -> List[int]:
    closed = []
    for item_id in open_cards(store, key):
        try:
            store.mark_answered(item_id, actor=CLAUDE)
            store.update(item_id, actor=JOE, state=rules.DONE, decided=lineage.Decided(lineage.CARNIVORE, CLOSE_DETAIL))
            closed.append(item_id)
        except TaskManagerError as exc:
            logger.info("task_manager_terminal_mirror_close_skipped", item=item_id, error=str(exc)[:200])
    return closed


async def _session(ctx: CplugContext, session_id: str) -> Optional[tuple]:
    info = next((i for i in await ctx.sessions.list() if i.session.id == session_id), None)
    project = getattr(info, "project_id", None) if info else None
    key = (await ctx.sessions.durable_keys([info])).get(session_id) if info else None
    return (str(project), key) if project is not None and key else None


async def on_event(ctx: CplugContext, event: ask_events.AskEvent) -> None:
    try:
        store = service.store(ctx)
        if event.opened:
            found = await _session(ctx, event.session_id)
            if found is None:
                return
            _keys[event.session_id] = found[1]
            posted = await asyncio.to_thread(post_card, store, found[0], found[1], event.text)
            if posted is not None:
                logger.info("task_manager_terminal_mirror_opened", item=posted, reason=event.reason)
            return
        key = _keys.pop(event.session_id, None) or (await _session(ctx, event.session_id) or (None, None))[1]
        if key:
            await asyncio.to_thread(close_cards, store, key)
    except ERRORS as exc:
        logger.warning("task_manager_terminal_mirror_failed", error_type=type(exc).__name__, error=str(exc)[:200])


async def answer_dialog(ctx: CplugContext, item_id: int, text: str) -> bool:
    answer = ports.get(ask_events.ANSWER_PORT)
    if answer is None or not text.strip():
        return False
    try:
        store = service.store(ctx)
        with closing(store._read_connection()) as conn:
            row = conn.execute("SELECT created_key FROM work_items WHERE id = ? AND deleted = 0 AND state != ?", (item_id, rules.DONE)).fetchone()
        if row is None or item_id not in await asyncio.to_thread(open_cards, store, row[0]):
            return False
        infos = await ctx.sessions.list()
        keys = await ctx.sessions.durable_keys(infos)
        session_id = next((sid for sid, k in keys.items() if k == row[0]), None)
        return bool(session_id) and await answer(session_id, text)
    except ERRORS as exc:
        logger.warning("task_manager_terminal_mirror_answer_failed", error_type=type(exc).__name__, error=str(exc)[:200])
        return False


def start(ctx: CplugContext) -> None:
    global _unsubscribe
    stop()
    loop = asyncio.get_running_loop()

    def listener(event: ask_events.AskEvent) -> None:
        def spawn() -> None:
            task = loop.create_task(on_event(ctx, event), name="task-manager-terminal-mirror")
            _pending.add(task)
            task.add_done_callback(_pending.discard)

        loop.call_soon_threadsafe(spawn)

    _unsubscribe = ask_events.subscribe(listener)


def stop() -> None:
    global _unsubscribe
    if _unsubscribe is not None:
        _unsubscribe()
        _unsubscribe = None
