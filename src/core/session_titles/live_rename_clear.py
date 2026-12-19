
from __future__ import annotations

from contextlib import nullcontext
from typing import Any, Awaitable, Callable, Optional

import structlog

logger = structlog.get_logger()

KEY_CLEAR_LINE: bytes = b"\x15"
MAX_CLEAR_PRESSES: int = 3
CLEARED: str = "cleared"
OWNER_TEXT: str = "owner_text_left"
OWNER_TYPING: str = "owner_typing_left"
UNREAD: str = "unread_left"
STUCK: str = "not_cleared"


def _is_ours(box: str, text: str) -> bool:
    key = "".join(box.split())
    return bool(key) and key in "".join(text.split())


async def clear_our_text(backend: Any, tmux_session: str, text: str, *, capture: Callable[[Any], Awaitable[Optional[str]]],
                         typed_recently: Callable[[], bool]) -> str:
    from src.core.session_delivery import input_box  # noqa: PLC0415
    from src.core.tmux_one_shot import holds_lock, pane_lock  # noqa: PLC0415

    async with (nullcontext() if holds_lock(tmux_session) else pane_lock(tmux_session)):
        presses = 0
        while True:
            screen = await capture(backend)
            box = input_box.box_text(screen) if screen is not None else None
            if box is None:
                return UNREAD
            if box == "":
                break
            if not _is_ours(box, text):
                return OWNER_TEXT
            if typed_recently():
                return OWNER_TYPING
            if presses >= MAX_CLEAR_PRESSES:
                logger.warning("live_rename_box_not_cleared", tmux_session=tmux_session, presses=presses)
                return STUCK
            await backend.write(KEY_CLEAR_LINE)
            presses += 1
    if presses:
        logger.info("live_rename_box_cleared", tmux_session=tmux_session, presses=presses,
                    note="our own /rename text was taken back out of the box")
    return CLEARED
