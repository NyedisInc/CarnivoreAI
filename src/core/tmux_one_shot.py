
from __future__ import annotations

import asyncio
import contextvars
import json
import os
import time
from contextlib import contextmanager, nullcontext
from typing import Any, Awaitable, Callable, Dict, Iterator, Optional

import structlog

from src.core.session_delivery import input_box, input_lock, send_cap
from src.core.session_delivery.box_guard import PasteBoxBusyError
from src.core.session_delivery.send_guard import PasteStoppedError, SendGuard, SendStalledError, box_of, capture_pane

logger = structlog.get_logger()

SETTLE_TIMEOUT_SECONDS: float = 3.0

SETTLE_POLL_SECONDS: float = 0.02

QUIET_SECONDS: float = 0.35
QUIET_MAX_SECONDS: float = 4.0
SUBMIT_ATTEMPTS: int = 3
SUBMIT_VERIFY_SECONDS: float = 1.5
SUBMIT_POLL_SECONDS: float = 0.05

ENTER_BYTES: bytes = b"\r"

_PASTE_LOCKS: Dict[str, asyncio.Lock] = {}


def _lock_for(tmux_session: Optional[str]) -> asyncio.Lock:
    return _PASTE_LOCKS.setdefault(tmux_session or "", asyncio.Lock())


def pane_lock(tmux_session: Optional[str]) -> asyncio.Lock:
    return _lock_for(tmux_session)


_CALLER_HOLDS: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("pane_lock_held_by_caller", default=None)


@contextmanager
def caller_holds_lock(tmux_session: Optional[str]) -> Iterator[None]:
    token = _CALLER_HOLDS.set(tmux_session)
    try:
        yield
    finally:
        _CALLER_HOLDS.reset(token)


def holds_lock(tmux_session: Optional[str]) -> bool:
    return tmux_session is not None and _CALLER_HOLDS.get() == tmux_session


class PasteNotSettledError(RuntimeError):
    pass


class PasteNotSubmittedError(RuntimeError):
    pass


DELIVERY_GRACE_SECONDS: float = 6.0
TRANSCRIPT_TAIL_BYTES: int = 8 * 1024 * 1024
SNIPPET_CHARS: int = 80
TRANSCRIPT_LOOKUP_SECONDS: float = 2.0


class _Delivery:

    def __init__(self, snippet: Optional[str], path: Optional[str]) -> None:
        self.snippet, self.path = snippet, path
        self.baseline = self._count()

    @staticmethod
    def snippet_of(text: str) -> Optional[str]:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return lines[-1][-SNIPPET_CHARS:] if lines and len(lines[-1]) >= 8 else None

    @classmethod
    def start(cls, backend: Any, text: str) -> "_Delivery":
        snippet = cls.snippet_of(text)
        path: Optional[str] = None
        try:
            from src.core.attention.registry_index import registry_for_session
            from src.core.pack.carry.transcript_scan import transcript_path

            rec = registry_for_session(tmux_name=backend.tmux_session)
            if rec.verdict == "ok" and rec.session_uuid and rec.cwd:
                path = transcript_path(rec.cwd, rec.session_uuid)
        except (OSError, ValueError, AttributeError) as exc:
            logger.warning("one_shot_transcript_unresolved", error=str(exc))
        return cls(snippet, path)

    def _count(self) -> int:
        if not (self.snippet and self.path):
            return 0
        needle = json.dumps(self.snippet, ensure_ascii=False)[1:-1]
        try:
            with open(self.path, "rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                fh.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
                return fh.read().decode("utf-8", "replace").count(needle)
        except OSError:
            return 0

    def landed(self, capture: Optional[bytes]) -> bool:
        if not self.snippet:
            return False
        if capture is not None:
            lines = input_box.strip_escapes(capture.decode("utf-8", "replace")).split("\n")
            span = input_box.box_span(lines)
            outside = lines[:span[0] + 1] + lines[span[1]:] if span is not None else lines
            if any(self.snippet in ln for ln in outside):
                return True
        return self._count() > self.baseline


async def _wait_quiet(backend: Any, last: bytes, guard: Optional[SendGuard] = None) -> bytes:
    start = time.monotonic()
    stable_since = start
    while time.monotonic() - start < QUIET_MAX_SECONDS:
        await asyncio.sleep(SETTLE_POLL_SECONDS)
        if guard is not None:
            await guard.checkpoint()
        cur = await capture_pane(backend)
        if cur is None:
            continue
        if cur != last:
            last, stable_since = cur, time.monotonic()
        elif time.monotonic() - stable_since >= QUIET_SECONDS:
            break
    return last


async def _submit_verified(backend: Any, baseline: bytes, delivery: Optional[_Delivery] = None,
                           guard: Optional[SendGuard] = None) -> int:
    for press in range(1, SUBMIT_ATTEMPTS + 1):
        if guard is not None and not await guard.before_enter(allow_empty=press > 1):
            return press - 1
        await backend._write_via_hex_keys(ENTER_BYTES)
        deadline = time.monotonic() + SUBMIT_VERIFY_SECONDS
        while time.monotonic() < deadline:
            await asyncio.sleep(SUBMIT_POLL_SECONDS)
            if guard is not None and await guard.checkpoint_after_enter():
                return press
            cur = await capture_pane(backend)
            if cur is None:
                continue
            box = box_of(cur)
            if box is not None:
                if box == "":
                    return press
            elif cur != baseline:
                return press
            if delivery is not None and delivery.landed(cur):
                return press
    if delivery is not None:
        grace = time.monotonic() + DELIVERY_GRACE_SECONDS
        while time.monotonic() < grace:
            await asyncio.sleep(SUBMIT_VERIFY_SECONDS / 3)
            if guard is not None and await guard.checkpoint_after_enter():
                return SUBMIT_ATTEMPTS
            cur = await capture_pane(backend)
            if cur is not None and (box_of(cur) == "" or delivery.landed(cur)):
                return SUBMIT_ATTEMPTS
    raise PasteNotSubmittedError(
        f"the text is in the input box but {SUBMIT_ATTEMPTS} Enter presses did not submit it")


async def paste_and_submit(
    backend: Any,
    text: str,
    gate: Optional[Callable[[], Awaitable[None]]] = None,
    require_empty_input: bool = False,
    family: Optional[str] = None,
) -> None:
    async with (nullcontext() if holds_lock(backend.tmux_session) else _lock_for(backend.tmux_session)):
        if gate is not None:
            await gate()
        window = input_lock.open_window(backend.tmux_session or "")
        guard = SendGuard(backend, window, text, family, require_box=require_empty_input)

        stopped: Optional[PasteStoppedError] = None
        progress = send_cap.SendProgress()
        try:
            await send_cap.run_capped(window, _send_body(backend, text, window, guard, family, progress), progress)
        except SendStalledError as stalled:
            if not stalled.pasted:
                raise PasteNotSettledError(
                    f"the send was cut off ({stalled.reason}) before the paste, so nothing was pasted") from stalled
            stopped = stalled
            raise
        except PasteStoppedError as stop:
            stopped = stop
            raise
        finally:
            flushed = await input_lock.close_window(window, lambda keys: backend.write(keys.encode("utf-8")))
            if stopped is not None:
                guard.settle_stop(stopped, flushed)


async def _send_body(backend: Any, text: str, window: input_lock.SendWindow, guard: SendGuard, family: Optional[str],
                     progress: "send_cap.SendProgress") -> None:
    async def read_before_paste() -> bytes:
        return await _read_before_paste(backend, family)

    await read_before_paste()
    await _paste_settle_submit(backend, text, b"", window, guard, read_before_paste, progress)


async def _read_before_paste(backend: Any, family: Optional[str]) -> bytes:
    before = await capture_pane(backend)
    if before is None:
        raise PasteNotSettledError(
            "the pane could not be captured before the paste, so a change could not have been measured afterwards"
        )
    if input_box.guards_box(family) and input_box.draft_in_box(before.decode("utf-8", "replace")):
        raise PasteBoxBusyError("the input box already holds text, so nothing was pasted")
    return before


async def _paste_settle_submit(
    backend: Any,
    text: str,
    before: bytes,
    window: input_lock.SendWindow,
    guard: SendGuard,
    read_before: Optional[Callable[[], Awaitable[bytes]]] = None,
    progress: Optional["send_cap.SendProgress"] = None,
) -> None:
    try:
        delivery = await asyncio.wait_for(asyncio.to_thread(_Delivery.start, backend, text), TRANSCRIPT_LOOKUP_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("one_shot_transcript_lookup_timed_out", tmux_session=backend.tmux_session, seconds=TRANSCRIPT_LOOKUP_SECONDS)
        delivery = _Delivery(_Delivery.snippet_of(text), None)
    if window.aborted:
        raise PasteNotSettledError(f"the send was aborted ({window.abort_reason}) before the paste, so nothing was pasted")
    if read_before is not None:
        before = await read_before()
    data = text.encode("utf-8")
    if progress is not None:
        progress.pasting = True
    await backend._write_via_paste_buffer(data, bracketed=True)

    deadline = time.monotonic() + SETTLE_TIMEOUT_SECONDS
    polls = 0
    while True:
        await guard.checkpoint()
        after = await capture_pane(backend)
        polls += 1
        if after is not None and after != before:
            break
        if time.monotonic() >= deadline:
            box = box_of(after)
            if box:
                break
            logger.warning(
                "one_shot_paste_not_settled",
                tmux_session=backend.tmux_session,
                bytes=len(data),
                polls=polls,
                budget_seconds=SETTLE_TIMEOUT_SECONDS,
            )
            raise PasteNotSubmittedError(
                "the pane did not visibly change within "
                f"{SETTLE_TIMEOUT_SECONDS}s of the paste, so the body was "
                "not submitted"
            )
        await asyncio.sleep(SETTLE_POLL_SECONDS)

    stable = await _wait_quiet(backend, after, guard)
    presses = await _submit_verified(backend, stable, delivery, guard)
    logger.info(
        "one_shot_paste_submitted",
        tmux_session=backend.tmux_session,
        bytes=len(data),
        polls=polls,
        enter_presses=presses,
    )
