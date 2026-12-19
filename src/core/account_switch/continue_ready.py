
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Optional

from src.core.approvals.extract import extract_dialog
from src.core.attention.screen_read import capture_screen
from src.core.session_startup_gate import startup_screen_kind
from src.core.session_delivery import input_box

SETTLE_SECONDS = 3.0

Capture = Callable[[], Awaitable[Optional[str]]]


def shows_empty_prompt(screen: Optional[str], *, family: str = "claude", is_agy: bool = False) -> bool:
    if not screen:
        return False
    if is_agy:
        from src.core.approvals.dialog_gate import agy_screen_open

        if agy_screen_open(screen):
            return False
    elif extract_dialog(screen, family) is not None:
        return False
    if startup_screen_kind(screen) is not None:
        return False
    return input_box.box_text(screen) == ""


def _capturer(manager: Any, tmux_name: str) -> Capture:
    async def capture() -> Optional[str]:
        return await asyncio.to_thread(capture_screen, manager.tmux_socket_name(), tmux_name)

    return capture


def _screen_kind(info: Any) -> tuple[str, bool]:
    from src.core.agy.identity import info_is_agy

    family = getattr(info, "agent_family", None) or "claude"
    return (family, info_is_agy(info))


async def at_empty_prompt(manager: Any, info: Any, *, capture: Optional[Capture] = None) -> bool:
    family, is_agy = _screen_kind(info)
    return shows_empty_prompt(await (capture or _capturer(manager, info.tmux_session))(), family=family, is_agy=is_agy)


async def settled_at_empty_prompt(
    manager: Any, info: Any, *, settle: float = SETTLE_SECONDS, capture: Optional[Capture] = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> bool:
    family, is_agy = _screen_kind(info)
    read = capture or _capturer(manager, info.tmux_session)
    first = await read()
    if not shows_empty_prompt(first, family=family, is_agy=is_agy):
        return False
    await sleep(settle)
    return await read() == first
