
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, Dict, Optional, Set

import structlog

from src.core.app_alerts import constants as AK
from src.core.app_alerts import service

logger = structlog.get_logger()

KEY_PREFIX = "sessions.unsent_in_box."
TITLE_KEY = "app_alert.sessions.unsent_in_box.title"
DETAIL_KEY = "app_alert.sessions.unsent_in_box.detail"
UNCERTAIN_TITLE_KEY = "app_alert.sessions.unsent_uncertain.title"
UNCERTAIN_DETAIL_KEY = "app_alert.sessions.unsent_uncertain.detail"

RECHECK_DELAYS: tuple = (60, 300, 900)

BoxReader = Callable[[], Awaitable[Optional[str]]]

_standing: Dict[str, str] = {}
_asked: Set[str] = set()
_rechecks: Dict[str, "asyncio.Task[None]"] = {}


def _key(tmux_name: str) -> str:
    return KEY_PREFIX + tmux_name


async def raise_unsent(tmux_name: Optional[str], label: Optional[str], *, uncertain: bool = False,
                       reader: Optional[BoxReader] = None) -> bool:
    title = UNCERTAIN_TITLE_KEY if uncertain else TITLE_KEY
    if not tmux_name or _standing.get(tmux_name) == title:
        return False
    row = await asyncio.to_thread(
        lambda: service.raise_alert(_key(tmux_name), source="sessions", severity=AK.SEV_WARN, title_key=title,
                                    detail_key=UNCERTAIN_DETAIL_KEY if uncertain else DETAIL_KEY,
                                    params={"session": label or tmux_name}, sticky=False, auto_resolve=True))
    if row is None:
        return False
    _standing[tmux_name] = title
    _asked.discard(tmux_name)
    if reader is not None:
        _start_recheck(tmux_name, reader)
    return True


def _start_recheck(tmux_name: str, reader: BoxReader) -> None:
    _stop_recheck(tmux_name)
    try:
        _rechecks[tmux_name] = asyncio.get_running_loop().create_task(_recheck(tmux_name, reader))
    except RuntimeError:
        logger.debug("unsent_alert_recheck_not_started", tmux_session=tmux_name)


def _stop_recheck(tmux_name: str) -> None:
    task = _rechecks.pop(tmux_name, None)
    if task is not None and task is not asyncio.current_task():
        task.cancel()


async def _recheck(tmux_name: str, reader: BoxReader, delays: Optional[tuple] = None) -> None:
    for delay in RECHECK_DELAYS if delays is None else delays:
        await asyncio.sleep(delay)
        if tmux_name not in _standing:
            return
        try:
            box = await reader()
        except (OSError, RuntimeError) as exc:
            logger.debug("unsent_alert_recheck_unread", tmux_session=tmux_name, error_type=type(exc).__name__)
            continue
        if box == "":
            await clear(tmux_name)
            return
    _rechecks.pop(tmux_name, None)


async def clear(tmux_name: Optional[str]) -> bool:
    if not tmux_name:
        return False
    if tmux_name not in _standing and tmux_name in _asked:
        return False
    result = await asyncio.to_thread(service.resolve_checked, _key(tmux_name))
    if not result.ok:
        return False
    _standing.pop(tmux_name, None)
    _asked.add(tmux_name)
    _stop_recheck(tmux_name)
    return bool(result.rows)
