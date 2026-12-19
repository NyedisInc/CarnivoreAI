
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, List, Optional, Protocol

import structlog

from src.core.session_status import KNOWN_SHELL_COMMANDS
from src.core.session_titles.live_rename import PendingLiveRename

logger = structlog.get_logger()

STRIKES_NEEDED: int = 3
_PANE_DEAD = "1"
_STRIKES: Dict[str, int] = {}


class _Registry(Protocol):

    def get_session(self, session_id: str) -> Optional[Any]:
        pass

    def get_backend(self, session_id: str) -> Optional[Any]:
        pass


class _Queue(Protocol):

    def begin(self, pending: PendingLiveRename, now: float) -> None:
        pass

    def end(self, session_id: str) -> None:
        pass

    def drop_undelivered(self, pending: PendingLiveRename, reason: str, *, push: bool) -> bool:
        pass


async def _read_row(backend: Any, tmux_name: str) -> Optional[dict]:
    from src.core.sessions import guarded_paste  # noqa: PLC0415

    return await guarded_paste.read_pane_row(backend, tmux_name)


async def _read_screen(backend: Any) -> Optional[str]:
    from src.core.session_delivery.send_guard import capture_pane  # noqa: PLC0415

    raw = await capture_pane(backend)
    return raw.decode("utf-8", "replace") if raw is not None else None


def _processes_under(pane_pid: int) -> Optional[List[str]]:
    from src.core.attention.parent_map import descends_from  # noqa: PLC0415
    from src.core.claude_resume_argv import list_process_table  # noqa: PLC0415

    rows = list_process_table()
    if rows is None:
        return None
    parents = {row.pid: row.ppid for row in rows}
    return [row.command for row in rows if row.pid != pane_pid and descends_from(row.pid, pane_pid, parents)]


def _registry_verdict(tmux_name: str) -> str:
    from src.core.attention.registry_index import registry_for_session  # noqa: PLC0415

    return registry_for_session(tmux_name=tmux_name).verdict


def _only_shells(commands: List[str]) -> bool:
    for command in commands:
        parts = command.split()
        program = os.path.basename(parts[0]).lstrip("-").lower() if parts else ""
        if "claude" in command.lower() or program not in KNOWN_SHELL_COMMANDS:
            return False
    return True


async def claude_is_gone(registry: _Registry, session_id: str) -> bool:
    from src.core.attention.registry_record import REG_ABSENT, REG_STALE  # noqa: PLC0415
    from src.core.session_startup_gate import startup_screen_kind  # noqa: PLC0415

    session, backend = registry.get_session(session_id), registry.get_backend(session_id)
    if session is None or backend is None:
        return False
    row = await _read_row(backend, session.tmux_session)
    if row is None:
        return False
    if (row.get("pane_dead") or "").strip() == _PANE_DEAD:
        return True
    pane_pid = row.get("pid")
    if (row.get("pane_current_command") or "").strip() not in KNOWN_SHELL_COMMANDS or not isinstance(pane_pid, int):
        return False
    screen = await _read_screen(backend)
    if screen is None or startup_screen_kind(screen) is not None:
        return False
    if await asyncio.to_thread(_registry_verdict, session.tmux_session) not in (REG_ABSENT, REG_STALE):
        return False
    under = await asyncio.to_thread(_processes_under, pane_pid)
    return under is not None and _only_shells(under)


async def check(registry: _Registry, queue: _Queue, pending: PendingLiveRename) -> bool:
    sid = pending.session_id
    queue.begin(pending, time.time())
    try:
        gone = await claude_is_gone(registry, sid)
    except (OSError, ValueError, RuntimeError) as exc:
        logger.debug("live_rename_exit_unmeasured", session_id=sid, error=str(exc))
        gone = False
    finally:
        queue.end(sid)
    _STRIKES[sid] = _STRIKES.get(sid, 0) + 1 if gone else 0
    if _STRIKES[sid] < STRIKES_NEEDED:
        return False
    _STRIKES.pop(sid, None)
    return queue.drop_undelivered(pending, "claude_exited_to_shell", push=True)


def forget(session_id: str) -> None:
    _STRIKES.pop(session_id, None)
