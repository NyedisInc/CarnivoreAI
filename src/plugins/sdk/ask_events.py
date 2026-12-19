
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List

import structlog

logger = structlog.get_logger()

ANSWER_PORT = "host.ask_answer"


@dataclass(frozen=True)
class AskEvent:

    session_id: str
    key: str
    opened: bool
    reason: str = ""
    text: str = ""


Listener = Callable[[AskEvent], None]

_listeners: List[Listener] = []


def subscribe(listener: Listener) -> Callable[[], None]:
    _listeners.append(listener)

    def unsubscribe() -> None:
        if listener in _listeners:
            _listeners.remove(listener)

    return unsubscribe


def publish(event: AskEvent) -> None:
    for listener in list(_listeners):
        try:
            listener(event)
        except Exception as exc:  # noqa: BLE001
            logger.warning("cplug_ask_listener_failed", session_id=event.session_id, error=str(exc), error_type=type(exc).__name__)


def reset() -> None:
    _listeners.clear()
