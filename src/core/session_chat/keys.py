
from __future__ import annotations

from typing import Any, Dict

import structlog

from src.core.approvals.dialog_gate import CLEAR, OPEN, dialog_verdict
from src.core.budget_hold.gate import live_hold_check
from src.core.session_chat.ports import ChatRefused
from src.core.session_chat.switch import require_on
from src.core.session_delivery import input_lock

log = structlog.get_logger(__name__)

KEY_BYTES: Dict[str, str] = {
    "UP": "\x1b[A", "DOWN": "\x1b[B", "RIGHT": "\x1b[C", "LEFT": "\x1b[D", "ESC": "\x1b", "ENTER": "\r", "UNDO": "\x1f",
    "STASH": "\x13", "TAB": "\t", "SHIFT_TAB": "\x1b[Z",
}
KEY_UNKNOWN = "key_unknown"
DIALOG_OPEN = "pane_dialog_open"
DIALOG_UNREADABLE = "dialog_unreadable"
NOT_RUNNING = "session_not_running"
BUDGET_HELD = "budget_held"


async def press_key(host: Any, app: Any, key: str, name: str) -> Dict[str, Any]:
    require_on()
    data = KEY_BYTES.get(name)
    if data is None:
        raise ChatRefused(KEY_UNKNOWN, f"{name!r} is not a key the chat can press")
    subject = await host.resolve(key)
    target = await host.target(subject.session_uuid)
    if target is None or target.asleep or target.dead:
        raise ChatRefused(NOT_RUNNING, "the session is not running")
    verdict = await dialog_verdict(app.state, target.session_id)
    if verdict != CLEAR:
        code = DIALOG_OPEN if verdict == OPEN else DIALOG_UNREADABLE
        log.info("session_chat_key_refused", session_id=target.session_id, code=code, key=name)
        raise ChatRefused(code, "a dialog is open in the pane, or the pane could not be read")
    manager = app.state.session_manager
    held = await live_hold_check(manager, target.session_id, data)
    if held.held:
        log.info("session_chat_key_refused", session_id=target.session_id, code=BUDGET_HELD, key=name)
        raise ChatRefused(BUDGET_HELD, f"{held.item} is at its budget")
    tmux_name = manager.tmux_name_for(target.session_id)

    async def send(held: str) -> object:
        return await manager.send_input(held, session_id=target.session_id)

    if input_lock.admit(tmux_name, data, send) is input_lock.Admission.HELD:
        return {"sent": True, "held_until_send_ends": True}
    await manager.send_input(data, session_id=target.session_id)
    return {"sent": True}
