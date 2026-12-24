
from __future__ import annotations

import asyncio
import threading
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from typing import AsyncIterator, Callable, Deque, Iterator, Optional

import structlog

logger = structlog.get_logger()

BOUND_SECONDS = 60.0
SETTLE_SECONDS = 10.0
TURN_SECONDS = 20.0


class _Turn:

    def __init__(self, grant: Callable[[bool], None]) -> None:
        self.grant = grant
        self.timer: Optional[threading.Timer] = None


def _after(seconds: float, action: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(seconds, action)
    timer.daemon = True
    timer.start()
    return timer


class QuietGate:

    def __init__(self, *, bound: float = BOUND_SECONDS, settle: float = SETTLE_SECONDS, turn: float = TURN_SECONDS) -> None:
        self._lock = threading.RLock()
        self._queue: Deque[_Turn] = deque()
        self._holder: Optional[_Turn] = None
        self._down = False
        self._settle_seconds, self._turn_seconds = settle, turn
        self._settle: Optional[threading.Timer] = None
        self.is_open = False
        self._bound = _after(bound, lambda: self.open("no_list_asked"))

    def list_sent(self) -> None:
        with self._lock:
            if self._settle is None and not self.is_open and not self._down:
                self._settle = _after(self._settle_seconds, lambda: self.open("list_sent"))

    def open(self, reason: str) -> None:
        with self._lock:
            if self.is_open or self._down:
                return
            self.is_open = True
            self._cancel_timers()
            logger.info("boot_quiet_gate_opened", reason=reason, waiting=len(self._queue))
            self._advance()

    def close(self) -> None:
        with self._lock:
            self._down = True
            self._cancel_timers()
            waiting = list(self._queue)
            self._queue.clear()
            if self._holder is not None and self._holder.timer is not None:
                self._holder.timer.cancel()
        for turn in waiting:
            turn.grant(False)

    def _cancel_timers(self) -> None:
        self._bound.cancel()
        if self._settle is not None:
            self._settle.cancel()

    def _advance(self) -> None:
        if not self.is_open or self._holder is not None or not self._queue:
            return
        turn = self._holder = self._queue.popleft()
        turn.timer = _after(self._turn_seconds, lambda: self._leave(turn))
        turn.grant(True)

    def _join(self, turn: _Turn) -> None:
        with self._lock:
            if not self._down:
                self._queue.append(turn)
                self._advance()
                return
        turn.grant(False)

    def _leave(self, turn: _Turn) -> None:
        with self._lock:
            if self._holder is turn:
                if turn.timer is not None:
                    turn.timer.cancel()
                self._holder = None
                self._advance()
            elif turn in self._queue:
                self._queue.remove(turn)

    @contextmanager
    def turn_sync(self) -> Iterator[bool]:
        woken = threading.Event()
        answer: list[bool] = []

        def grant(run: bool) -> None:
            answer.append(run)
            woken.set()

        turn = _Turn(grant)
        self._join(turn)
        try:
            woken.wait()
            yield answer[0]
        finally:
            self._leave(turn)

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[bool]:
        loop = asyncio.get_running_loop()
        woken: "asyncio.Future[bool]" = loop.create_future()

        def settle(run: bool) -> None:
            if not woken.done():
                woken.set_result(run)

        def grant(run: bool) -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(settle, run)

        turn = _Turn(grant)
        self._join(turn)
        try:
            yield await woken
        finally:
            self._leave(turn)


_gate: Optional[QuietGate] = None


def arm(**seconds: float) -> QuietGate:
    global _gate
    disarm()
    _gate = QuietGate(**seconds)
    return _gate


def disarm() -> None:
    global _gate
    gate, _gate = _gate, None
    if gate is not None:
        gate.close()


def is_open() -> bool:
    return _gate is None or _gate.is_open


def list_sent() -> None:
    if _gate is not None:
        _gate.list_sent()


@contextmanager
def turn_sync() -> Iterator[bool]:
    if _gate is None:
        yield True
        return
    with _gate.turn_sync() as run:
        yield run


@asynccontextmanager
async def turn() -> AsyncIterator[bool]:
    if _gate is None:
        yield True
        return
    async with _gate.turn() as run:
        yield run
