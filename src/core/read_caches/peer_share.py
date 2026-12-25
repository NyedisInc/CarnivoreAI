
from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Awaitable, Callable, Dict, Hashable, Optional, Tuple, TypeVar

import structlog

from src.core.read_caches import ttl_flight

logger = structlog.get_logger()
T = TypeVar("T")


class PeerBusy(Exception):
    pass


class PeerLane:

    def __init__(self, name: str, slots: int, wait_seconds: float) -> None:
        self.name, self.slots, self.wait_seconds = name, slots, wait_seconds
        self._gate: Optional[Tuple[asyncio.AbstractEventLoop, asyncio.Semaphore]] = None

    async def run(self, work: Callable[[], Awaitable[T]]) -> T:
        loop = asyncio.get_running_loop()
        if self._gate is None or self._gate[0] is not loop:
            self._gate = (loop, asyncio.Semaphore(self.slots))
        gate = self._gate[1]
        try:
            await asyncio.wait_for(gate.acquire(), self.wait_seconds)
        except asyncio.TimeoutError:
            logger.info("peer_work_busy", lane=self.name)
            raise PeerBusy(self.name) from None
        try:
            return await work()
        finally:
            gate.release()


READ_LANE = PeerLane("reads", 2, 20.0)
EXCHANGE_LANE = PeerLane("exchange", 2, 3.0)


class SharedAnswers:

    def __init__(self, ttl: float, *, max_held: int = 32, on_change: bool = False) -> None:
        self.ttl, self.max_held, self._generation = ttl, max_held, 0
        self._done: Dict[Hashable, Tuple[float, Any]] = {}
        self._running: Dict[Hashable, "asyncio.Task[Any]"] = {}
        if on_change:
            ttl_flight.register(self)

    def invalidate(self) -> None:
        self._generation += 1
        self._done.clear()

    async def get(self, key: Hashable, build: Callable[[], Awaitable[T]], *, ttl: Optional[float] = None) -> T:
        hit = self._done.get(key)
        if hit is not None and time.monotonic() < hit[0]:
            return hit[1]
        loop = asyncio.get_running_loop()
        task = self._running.get(key)
        if task is None or task.done() or task.get_loop() is not loop:
            task = self._running[key] = loop.create_task(self._build(key, build, self.ttl if ttl is None else ttl))
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
        return await asyncio.shield(task)

    async def _build(self, key: Hashable, build: Callable[[], Awaitable[T]], ttl: float) -> T:
        generation = self._generation
        try:
            value = await build()
            if ttl > 0 and generation == self._generation:
                now = time.monotonic()
                for old in [k for k, (until, _) in self._done.items() if until <= now]:
                    del self._done[old]
                while len(self._done) >= self.max_held:
                    del self._done[next(iter(self._done))]
                kept = self._done[key] = (now + ttl, value)
                asyncio.get_running_loop().call_later(ttl, self._drop, key, kept)
            return value
        finally:
            if self._running.get(key) is asyncio.current_task():
                del self._running[key]

    def _drop(self, key: Hashable, kept: Tuple[float, Any]) -> None:
        if self._done.get(key) is kept:
            del self._done[key]


class MinAge:

    def __init__(self, seconds: float, *, max_held: int = 8) -> None:
        self.seconds, self.max_held = seconds, max_held
        self._held: Dict[Hashable, Tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def forget(self) -> None:
        with self._lock:
            self._held.clear()

    def get(self, key: Hashable, build: Callable[[], Optional[T]]) -> Optional[T]:
        with self._lock:
            hit = self._held.get(key)
            if hit is not None and time.monotonic() - hit[0] < self.seconds:
                return hit[1]
            value = build()
            if value is not None:
                self._held.pop(key, None)
                while len(self._held) >= self.max_held:
                    del self._held[next(iter(self._held))]
                self._held[key] = (time.monotonic(), value)
            return value
