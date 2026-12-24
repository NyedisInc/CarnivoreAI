
from __future__ import annotations

import asyncio
import subprocess
import time
from typing import Any, Awaitable, Callable, Dict, Optional

import structlog

from src.core.pack.cpu.sampler import PackCpuSampler, signature
from src.core.resource_push import notifier, topics

logger = structlog.get_logger()

TICK_SECONDS: float = 3.0
LEASE_SECONDS: float = 45.0
KEEPALIVE_SECONDS: float = 15.0
CACHE_SECONDS: float = 1.5


class PackCpuWatch:

    def __init__(
        self,
        sampler: PackCpuSampler,
        *,
        touch_pack: Optional[Callable[[], None]] = None,
        notify: Callable[[str], None] = notifier.notify,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.sampler = sampler
        self._touch_pack = touch_pack
        self._notify = notify
        self._sleep = sleep
        self._clock = clock
        self._lease_until = 0.0
        self._task: Optional["asyncio.Task[None]"] = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def touch(self) -> None:
        self._lease_until = self._clock() + LEASE_SECONDS
        if self._touch_pack is not None:
            try:
                self._touch_pack()
            except Exception:  # noqa: BLE001
                pass
        if not self.running:
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        last_sig: Any = None
        last_named = self._clock()
        while self._clock() < self._lease_until:
            await self._sleep(TICK_SECONDS)
            if self._clock() >= self._lease_until:
                break
            if self._touch_pack is not None:
                try:
                    self._touch_pack()
                except Exception:  # noqa: BLE001
                    pass
            try:
                reading: Dict[str, Any] = await asyncio.to_thread(self.sampler.read, 0.0)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                logger.warning("pack_cpu_sample_failed", error=str(exc))
                continue
            sig = signature(reading)
            if sig != last_sig or self._clock() - last_named >= KEEPALIVE_SECONDS:
                last_sig, last_named = sig, self._clock()
                self._notify(topics.PACK_CPU)
        self.sampler.clear_history()
        logger.debug("pack_cpu_sampler_idle")

    async def stop(self) -> None:
        self._lease_until = 0.0
        self.sampler.clear_history()
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
