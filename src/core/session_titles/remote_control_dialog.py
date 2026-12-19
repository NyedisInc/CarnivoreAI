
from __future__ import annotations

from typing import Callable, Optional, Tuple

import structlog

from src.core.session_titles import remote_control_screen as screen
from src.core.session_titles.remote_control_ports import (
    CLOSE_ATTEMPTS,
    KEY_ENTER,
    KEY_ESCAPE,
    KEY_UP,
    MAX_KEY_PRESSES,
    SCREEN_POLL_SECONDS,
    SCREEN_WAIT_SECONDS,
    ReconnectPorts,
)

logger = structlog.get_logger()


async def await_screen(ports: ReconnectPorts, sid: str, wanted: Callable[[Optional[str]], bool],
                       timeout: float) -> Tuple[bool, Optional[str]]:
    waited = 0.0
    while True:
        capture = await ports.capture(sid)
        if wanted(capture):
            return True, capture
        if waited >= timeout:
            return False, capture
        await ports.sleep(SCREEN_POLL_SECONDS)
        waited += SCREEN_POLL_SECONDS


async def walk_to_disconnect(ports: ReconnectPorts, sid: str) -> bool:
    for _ in range(MAX_KEY_PRESSES):
        seen = screen.classify_menu(await ports.capture(sid))
        if seen == screen.MENU_DISCONNECT:
            return await ports.press(sid, KEY_ENTER, lambda cap: screen.classify_menu(cap) == screen.MENU_DISCONNECT)
        if seen not in (screen.MENU_CONTINUE, screen.MENU_QR):
            return False
        moved = await ports.press(sid, KEY_UP, lambda cap, row=seen: screen.classify_menu(cap) == row)
        if moved:
            await await_screen(ports, sid, lambda cap, row=seen: screen.classify_menu(cap) != row, SCREEN_WAIT_SECONDS)
    return False


async def close_dialog(ports: ReconnectPorts, sid: str) -> bool:
    for _ in range(CLOSE_ATTEMPTS):
        if not screen.dialog_on_screen(await ports.capture(sid)):
            return True
        await ports.press(sid, KEY_ESCAPE, screen.dialog_on_screen)
        gone, _capture = await await_screen(ports, sid, lambda cap: not screen.dialog_on_screen(cap), SCREEN_WAIT_SECONDS)
        if gone:
            return True
    logger.error("rc_reconnect_dialog_left_open", session_id=sid,
                 note=f"the Remote Control dialog is still open after {CLOSE_ATTEMPTS} Escape presses")
    return False
