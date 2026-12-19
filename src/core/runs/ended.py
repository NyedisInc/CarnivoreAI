
from __future__ import annotations

from typing import Callable, Dict

import structlog

from src.core.runs.store import RunRecord

logger = structlog.get_logger()

Listener = Callable[[RunRecord], None]
_LISTENERS: Dict[str, Listener] = {}
_LISTENER_ERRORS = (RuntimeError, ValueError, LookupError, TypeError, OSError)


def listen(name: str, listener: Listener) -> None:
    _LISTENERS[name] = listener


def unlisten(name: str) -> None:
    _LISTENERS.pop(name, None)


def emit(run: RunRecord) -> None:
    for name, listener in list(_LISTENERS.items()):
        try:
            listener(run)
        except _LISTENER_ERRORS as exc:
            logger.warning("run_end_listener_failed", listener=name, run_id=run.id, error=type(exc).__name__)


__all__ = ["Listener", "emit", "listen", "unlisten"]
