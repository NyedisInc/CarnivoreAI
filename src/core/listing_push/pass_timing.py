
from __future__ import annotations

import asyncio
import contextvars
import functools
import time
from contextlib import contextmanager
from typing import Any, Awaitable, Callable, Dict, Iterator, Optional, TypeVar

import structlog

logger = structlog.get_logger()
T = TypeVar("T")

EVENT = "listing_pass_timing"
SLOW_PASS_SECONDS = 2.0
WAITS = ("thread", "lock", "loop")


class Clock:

    def __init__(self) -> None:
        self.stages: Dict[str, float] = {}
        self.waits: Dict[str, Dict[str, float]] = {}
        self.rows = 0
        self.joined = False
        self.began = self._last = time.perf_counter()
        self.ended: Optional[float] = None
        self._pending = dict.fromkeys(WAITS, 0.0)

    def lap(self, stage: str) -> None:
        now = time.perf_counter()
        pending, self._pending = self._pending, dict.fromkeys(WAITS, 0.0)
        self._book(stage, (now - self._last) * 1000.0, pending)
        self._last = now

    def _book(self, stage: str, ms: float, waits: Dict[str, float]) -> None:
        self.stages[stage] = self.stages.get(stage, 0.0) + ms
        held = self.waits.setdefault(stage, dict.fromkeys(WAITS, 0.0))
        for kind in WAITS:
            held[kind] += waits[kind]

    def wait(self, kind: str, seconds: float) -> None:
        self._pending[kind] += seconds * 1000.0

    def take(self, build: "Clock") -> None:
        for stage, ms in build.stages.items():
            self._book(stage, ms, build.waits[stage])
        self.joined = self.joined or build.joined or build.began < self.began
        self._last = time.perf_counter()

    def close(self) -> None:
        self.ended = time.perf_counter()


_CLOCK: "contextvars.ContextVar[Optional[Clock]]" = contextvars.ContextVar("listing_pass_clock", default=None)
_FINISHED: Dict[str, Clock] = {}
_STARTED: Dict[str, int] = {}


def _current() -> Optional[Clock]:
    clock = _CLOCK.get()
    return clock if clock is not None and clock.ended is None else None


def lap(stage: str) -> None:
    clock = _current()
    if clock is not None:
        clock.lap(stage)


def waited(kind: str, seconds: float) -> None:
    clock = _current()
    if clock is not None:
        clock.wait(kind, seconds)


def hop(fn: Callable[..., T]) -> Callable[..., T]:
    clock = _current()
    if clock is None:
        return fn
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return fn
    queued = time.perf_counter()

    def timed(*args: Any, **kwargs: Any) -> T:
        clock.wait("thread", time.perf_counter() - queued)
        try:
            return fn(*args, **kwargs)
        finally:
            done = time.perf_counter()
            try:
                loop.call_soon_threadsafe(lambda: clock.wait("loop", time.perf_counter() - done))
            except RuntimeError:
                pass

    return timed


def recorded(name: str) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Awaitable[T]]]:
    def decorate(build: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
        @functools.wraps(build)
        async def timed(*args: Any, **kwargs: Any) -> T:
            _STARTED[name] = _STARTED.get(name, 0) + 1
            clock = Clock()
            token = _CLOCK.set(clock)
            try:
                return await build(*args, **kwargs)
            finally:
                _CLOCK.reset(token)
                clock.close()
                _FINISHED[name] = clock
        return timed
    return decorate


def absorb(name: str) -> None:
    clock, build = _current(), _FINISHED.get(name)
    if clock is not None and build is not None and build.ended is not None and build.ended >= clock.began:
        clock.take(build)


class PassTimer:

    def __init__(self) -> None:
        self._began = time.perf_counter()
        self._live_builds = _STARTED.get("live", 0)
        self._clocks: Dict[str, Clock] = {}

    @contextmanager
    def collection(self, name: str) -> Iterator[Clock]:
        clock = Clock()
        token = _CLOCK.set(clock)
        try:
            yield clock
        finally:
            _CLOCK.reset(token)
            clock.close()
            self._clocks[name] = clock

    def finish(self, first: bool) -> None:
        total = time.perf_counter() - self._began
        if not self._clocks or not (first or total >= SLOW_PASS_SECONDS):
            return
        took = {name: round(((c.ended or c.began) - c.began) * 1000) for name, c in self._clocks.items()}
        slowest = max(took, key=lambda name: took[name])
        clock = self._clocks[slowest]
        waits = {stage: {kind: round(ms) for kind, ms in held.items() if ms >= 1} for stage, held in clock.waits.items()}
        logger.info(
            EVENT, first=first, total_ms=round(total * 1000), collections_ms=took,
            rows={name: c.rows for name, c in self._clocks.items()}, slowest=slowest,
            stages_ms={stage: round(ms) for stage, ms in clock.stages.items()},
            waits_ms={stage: held for stage, held in waits.items() if held},
            **{f"{kind}_wait_ms": round(sum(held[kind] for held in clock.waits.values())) for kind in WAITS},
            joined_build=clock.joined, live_builds=_STARTED.get("live", 0) - self._live_builds,
        )
