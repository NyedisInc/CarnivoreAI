
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import TYPE_CHECKING, Callable, List, Optional, Tuple

import structlog

from src.core.timeline import gate

if TYPE_CHECKING:
    from src.core.timeline.subscribe import TimelineBatch

logger = structlog.get_logger()

Listener = Callable[[str, Optional[str]], None]

MAX_POSITIONS: int = 1024

_listeners: List[Listener] = []
_lock = threading.Lock()
_hook_stop: Optional[Callable[[], None]] = None
_positions: "OrderedDict[Tuple[str, str], Tuple[int, Optional[str]]]" = OrderedDict()


def subscribe(listener: Listener) -> Callable[[], None]:
    global _hook_stop
    from src.plugins.sdk import timeline_events  # noqa: PLC0415

    with _lock:
        _listeners.append(listener)
        if _hook_stop is None:
            _hook_stop = timeline_events.subscribe(frozenset(), _on_batch)

    def unsubscribe() -> None:
        with _lock:
            if listener in _listeners:
                _listeners.remove(listener)
            if not _listeners:
                _end_hook_locked()

    return unsubscribe


def _end_hook_locked() -> None:
    global _hook_stop
    if _hook_stop is not None:
        _hook_stop()
        _hook_stop = None
    _positions.clear()


def _forget_positions() -> None:
    with _lock:
        _positions.clear()


gate.on_off(_forget_positions)


def _continues(batch: "TimelineBatch") -> bool:
    key = (batch.conv, batch.file_key)
    with _lock:
        last = _positions.pop(key, None)
        _positions[key] = (batch.to_pos.offset, batch.to_pos.serial)
        while len(_positions) > MAX_POSITIONS:
            _positions.popitem(last=False)
    return batch.reset is None and last == (batch.from_pos.offset, batch.from_pos.serial)


def _on_batch(batch: "TimelineBatch") -> None:
    if batch.session_uuid is None:
        return
    continues = _continues(batch)
    if continues and batch.to_pos.offset == batch.from_pos.offset:
        return
    publish_append(batch.session_uuid, None)


def publish_append(session_id: str, tmux_name: Optional[str] = None) -> None:
    with _lock:
        listeners = list(_listeners)
    for listener in listeners:
        try:
            listener(session_id, tmux_name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("cplug_transcript_listener_failed", session_id=session_id, error=str(exc),
                           error_type=type(exc).__name__)


def publish_watcher_append(session_id: str, tmux_name: Optional[str] = None, *, hook_covers: bool = True) -> None:
    if hook_covers and gate.hook_on():
        return
    publish_append(session_id, tmux_name)


def listening() -> bool:
    with _lock:
        return bool(_listeners)


def reset() -> None:
    with _lock:
        _listeners.clear()
        _end_hook_locked()
