
from __future__ import annotations

import asyncio
import enum
import threading
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional, Set, Tuple

import structlog

log = structlog.get_logger(__name__)

MAX_HELD_BYTES: int = 64 * 1024
ABORT_KEYS = frozenset({"\x1b", "\x03"})
ABORT_WAIT_SECONDS: float = 2.0
FLUSH_STEP_SECONDS: float = 3.0
REASON_KEY: str = "abort_key"
REASON_INTERRUPT: str = "interrupt"
REASON_DIALOG_ANSWER: str = "dialog_answer"
REASON_BUFFER_FULL: str = "held_buffer_full"
REASON_TERMINAL_INPUT: str = "terminal_input"
REASON_BOX_UNREAD: str = "input_box_unread"
REASON_SEND_TIMEOUT: str = "send_timeout"

Sender = Callable[[str], Awaitable[object]]


class SendWindowError(RuntimeError):
    pass


class Admission(enum.Enum):

    PASS = "pass"
    HELD = "held"


@dataclass
class SendWindow:

    tmux_name: str
    held: List[Tuple[str, Optional[Sender]]] = field(default_factory=list)
    held_bytes: int = 0
    abort_reason: Optional[str] = None
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    abort_event: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def aborted(self) -> bool:
        return self.abort_reason is not None

    def abort(self, reason: str) -> None:
        if self.abort_reason is None:
            self.abort_reason = reason
            self.abort_event.set()
            log.info("send_abort_requested", tmux_session=self.tmux_name, reason=reason)

    def hold(self, text: str, send: Optional[Sender] = None) -> None:
        if self.held_bytes >= MAX_HELD_BYTES:
            self.abort(REASON_BUFFER_FULL)
            log.error("held_keys_dropped_buffer_full", tmux_session=self.tmux_name, dropped_bytes=len(text.encode("utf-8")))
            return
        self.held.append((text, send))
        self.held_bytes += len(text.encode("utf-8"))
        if self.held_bytes >= MAX_HELD_BYTES:
            self.abort(REASON_BUFFER_FULL)


_WINDOWS: Dict[str, SendWindow] = {}


def open_window(tmux_name: str) -> SendWindow:
    if not tmux_name:
        raise SendWindowError("a send window needs the pane's tmux name")
    if tmux_name in _WINDOWS:
        raise SendWindowError(f"a send window is already open for {tmux_name}")
    window = SendWindow(tmux_name)
    _WINDOWS[tmux_name] = window
    return window


async def close_window(window: SendWindow, write: Callable[[str], Awaitable[None]]) -> bool:
    task = asyncio.ensure_future(_flush(window, write))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
    flushed = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return flushed


async def _flush(window: SendWindow, write: Callable[[str], Awaitable[None]]) -> bool:
    flushed = False
    try:
        while window.held:
            batches, window.held, window.held_bytes = window.held, [], 0
            for index, (text, send) in enumerate(batches):
                flushed = True
                try:
                    await asyncio.wait_for((send or write)(text), FLUSH_STEP_SECONDS)
                except asyncio.TimeoutError:
                    lost = sum(len(t.encode("utf-8")) for t, _ in batches[index:]) + window.held_bytes
                    log.error("held_keys_flush_timed_out", tmux_session=window.tmux_name, lost_bytes=lost)
                    window.held, window.held_bytes = [], 0
                    return flushed
                except (OSError, RuntimeError, ValueError) as exc:
                    log.error("held_keys_flush_failed", tmux_session=window.tmux_name, error_type=type(exc).__name__,
                              lost_bytes=len(text.encode("utf-8")))
    finally:
        if _WINDOWS.get(window.tmux_name) is window:
            del _WINDOWS[window.tmux_name]
        window.closed.set()
    return flushed


def admit(tmux_name: Optional[str], text: str, send: Optional[Sender] = None) -> Admission:
    window = _WINDOWS.get(tmux_name or "")
    if window is None:
        return Admission.PASS
    if text in ABORT_KEYS:
        window.abort(REASON_KEY)
    window.hold(text, send)
    return Admission.HELD


def abort_send(tmux_name: Optional[str], reason: str) -> bool:
    window = _WINDOWS.get(tmux_name or "")
    if window is None:
        return False
    window.abort(reason)
    return True


async def abort_and_wait(tmux_name: Optional[str], reason: str, *, timeout: float = ABORT_WAIT_SECONDS) -> bool:
    window = _WINDOWS.get(tmux_name or "")
    if window is None:
        return False
    window.abort(reason)
    try:
        await asyncio.wait_for(window.closed.wait(), timeout)
    except asyncio.TimeoutError:
        log.warning("send_abort_wait_timed_out", tmux_session=tmux_name, reason=reason, timeout_seconds=timeout)
    return True


class KeystrokeLog:

    def __init__(self) -> None:
        self._last: Dict[str, float] = {}
        self._claims: Dict[str, float] = {}
        self._lock = threading.Lock()

    def note(self, tmux_name: Optional[str], *, now: Optional[float] = None) -> None:
        if tmux_name:
            with self._lock:
                self._last[tmux_name] = time.monotonic() if now is None else now

    def age(self, tmux_name: Optional[str], *, now: Optional[float] = None) -> Optional[float]:
        with self._lock:
            at = self._last.get(tmux_name or "")
        return None if at is None else (time.monotonic() if now is None else now) - at

    def names_within(self, window: float, *, now: Optional[float] = None) -> Set[str]:
        t = time.monotonic() if now is None else now
        with self._lock:
            for name in [n for n, at in self._last.items() if t - at >= window]:
                del self._last[name]
            return set(self._last)

    def clear(self) -> None:
        with self._lock:
            self._last.clear()
            self._claims.clear()

    def claim(self, key: str, min_gap: float, *, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        with self._lock:
            if t - self._claims.get(key, float("-inf")) < min_gap:
                return False
            self._claims[key] = t
            return True


KEYSTROKES = KeystrokeLog()
