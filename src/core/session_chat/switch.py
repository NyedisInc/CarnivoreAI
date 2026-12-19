
from __future__ import annotations

from src.core.session_chat.ports import ChatRefused
from src.core.timeline import gate


def require_on() -> None:
    try:
        gate.require_on()
    except gate.TimelineOff as exc:
        raise ChatRefused("chat_off", str(exc)) from exc
