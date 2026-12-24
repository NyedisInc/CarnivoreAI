
from __future__ import annotations

import asyncio
import re
import sqlite3
from contextlib import closing
from typing import Any, Optional

import structlog

logger = structlog.get_logger()

PREFERENCE_FIELD: str = "mute_agent_spawned_sessions"

HELPERS_FIELD: str = "quiet_agent_helpers_only"

MODE_OFF: str = "off"
MODE_HELPERS: str = "helpers"
MODE_ALL: str = "all"

_NON_USER_SEQUENCES = re.compile(
    r"(?:"
    r"\x1b\[[IO]"
    r"|\x1b\[<[0-9;]+[Mm]"
    r"|\x1b\[M..."
    r"|\x1b\[[?>=]?[0-9;]*[cRn]"
    r"|\x1b\](?:10|11|12|4);[^\x07\x1b]*(?:\x07|\x1b\\)"
    r")+"
)

_takeover_in_flight: set[str] = set()
_takeover_tasks: set[asyncio.Task] = set()


def mode(app_state: Any) -> str:
    store = getattr(app_state, "ui_preferences_store", None)
    if store is None:
        return MODE_ALL
    try:
        values = store.read().get("values")
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("ghost_mode_pref_unreadable", error_type=type(exc).__name__)
        return MODE_ALL
    if not isinstance(values, dict) or values.get(PREFERENCE_FIELD) is not False:
        return MODE_ALL
    return MODE_HELPERS if values.get(HELPERS_FIELD) is True else MODE_OFF


def is_real_owner_input(text: str) -> bool:
    if not text:
        return False
    stripped = _NON_USER_SEQUENCES.sub("", text)
    return bool(stripped)


def _open_db(app_state: Any) -> Optional[sqlite3.Connection]:
    manager = getattr(app_state, "session_manager", None)
    opener = getattr(manager, "_writable_datastore_connection", None) if manager is not None else None
    if opener is None:
        return None
    try:
        return opener(fresh=True)
    except TypeError:
        return opener()


async def _resolve_uuid(app_state: Any, *, session_id: Optional[str], session_uuid: Optional[str]) -> Optional[str]:
    if session_uuid:
        return session_uuid
    if not session_id:
        return None
    manager = getattr(app_state, "session_manager", None)
    if manager is None:
        return None
    getter = getattr(manager, "get_session_info", None)
    if not callable(getter):
        return None
    info = await getter(session_id=session_id)
    if info is not None and getattr(info, "session_uuid", None):
        return str(info.session_uuid)
    row_id = getattr(info, "session_row_id", None) if info is not None else None
    if row_id is None:
        return None
    from src.core.session_store import uuid_for_row

    def _read_uuid() -> Optional[str]:
        conn = _open_db(app_state)
        if conn is None:
            return None
        with closing(conn):
            return uuid_for_row(conn, int(row_id))

    return await asyncio.to_thread(_read_uuid)


def _apply_policy_in_memory(app_state: Any, session_uuid: str, committed: dict, *, session_id: Optional[str] = None) -> None:
    manager = getattr(app_state, "session_manager", None)
    store = getattr(manager, "_notification_policy_store", None) if manager is not None else None
    if store is not None:
        store.apply(
            session_uuid,
            muted=bool(committed["muted"]),
            generation=int(committed["generation"]),
            agent_managed=bool(committed.get("agent_managed", False)),
        )
        store.bind_instance(
            session_uuid,
            tmux_name=committed.get("tmux_name"),
            tmux_created_epoch=committed.get("tmux_created_epoch"),
        )
    if bool(committed.get("agent_managed", False)) and manager is not None:
        unread_store = getattr(manager, "_unread_store", None)
        tmux_name = committed.get("tmux_name")
        epoch = committed.get("tmux_created_epoch")
        if unread_store is not None and tmux_name:
            try:
                unread_store.clear(tmux_name, epoch)
            except (TypeError, ValueError, OSError):
                pass
    publisher = getattr(app_state, "listing_publisher", None)
    if publisher is not None:
        try:
            publisher.wake()
        except Exception:
            pass
    if session_id:
        from src.core import session_change_notice
        session_change_notice.publish(app_state, {
            "type": "session.ghost_changed",
            "session_id": session_id,
            "session_uuid": session_uuid,
            "agent_managed": bool(committed.get("agent_managed", False)),
            "notifications_muted": bool(committed["muted"]),
        })


async def mark_ghost(
    app_state: Any,
    *,
    session_id: Optional[str] = None,
    session_uuid: Optional[str] = None,
    helper: bool = True,
) -> bool:
    wanted = mode(app_state)
    if wanted == MODE_OFF or (wanted == MODE_HELPERS and not helper):
        return False
    try:
        resolved_uuid = await _resolve_uuid(app_state, session_id=session_id, session_uuid=session_uuid)
        if not resolved_uuid:
            return False
        from src.core import session_store

        def _write() -> Optional[dict]:
            conn = _open_db(app_state)
            if conn is None:
                return None
            with closing(conn):
                return session_store.set_notification_mute(
                    conn,
                    resolved_uuid,
                    muted=wanted == MODE_ALL,
                    agent_managed=True,
                )

        committed = await asyncio.to_thread(_write)
        if committed is None:
            return False
        _apply_policy_in_memory(app_state, resolved_uuid, committed, session_id=session_id)
        logger.info("session_ghost_marked", session_id=session_id, session_uuid=resolved_uuid, mode=wanted)
        return True
    except (sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
        logger.warning("session_ghost_mark_failed", session_id=session_id, error_type=type(exc).__name__)
        return False


async def takeover_ghost(
    app_state: Any,
    *,
    session_id: Optional[str] = None,
    session_uuid: Optional[str] = None,
) -> bool:
    manager = getattr(app_state, "session_manager", None)
    if manager is not None and session_id:
        verdict = manager.notification_policy_for(session_id)
        if not getattr(verdict, "agent_managed", False):
            return False
        if not session_uuid and verdict.session_uuid:
            session_uuid = verdict.session_uuid
    elif manager is not None and session_uuid:
        verdict = manager.notification_policy_for_uuid(session_uuid)
        if not getattr(verdict, "agent_managed", False):
            return False

    try:
        resolved_uuid = await _resolve_uuid(app_state, session_id=session_id, session_uuid=session_uuid)
        if not resolved_uuid:
            return False
        from src.core import session_store

        def _write() -> Optional[dict]:
            conn = _open_db(app_state)
            if conn is None:
                return None
            with closing(conn):
                return session_store.set_notification_mute(
                    conn,
                    resolved_uuid,
                    muted=False,
                    agent_managed=False,
                )

        committed = await asyncio.to_thread(_write)
        if committed is None:
            return False
        _apply_policy_in_memory(app_state, resolved_uuid, committed, session_id=session_id)
        logger.info("session_ghost_taken_over", session_id=session_id, session_uuid=resolved_uuid)
        return bool(committed.get("changed"))
    except (sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
        logger.warning("session_ghost_takeover_failed", session_id=session_id, error_type=type(exc).__name__)
        return False


def schedule_owner_takeover(app: Any, session_id: Optional[str], text: str) -> bool:
    if not session_id or not is_real_owner_input(text):
        return False
    app_state = getattr(app, "state", None)
    manager = getattr(app_state, "session_manager", None) if app_state is not None else None
    if manager is None:
        return False
    verdict = manager.notification_policy_for(session_id)
    if not getattr(verdict, "agent_managed", False):
        return False
    if session_id in _takeover_in_flight:
        return False
    _takeover_in_flight.add(session_id)
    task = asyncio.get_running_loop().create_task(
        takeover_ghost(app_state, session_id=session_id, session_uuid=verdict.session_uuid)
    )
    _takeover_tasks.add(task)

    def _done(t: asyncio.Task) -> None:
        _takeover_in_flight.discard(session_id)
        _takeover_tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            logger.error("session_ghost_takeover_task_failed", session_id=session_id, error_type=type(t.exception()).__name__)

    task.add_done_callback(_done)
    return True
