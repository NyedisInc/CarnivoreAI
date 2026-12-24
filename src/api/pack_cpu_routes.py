
from __future__ import annotations

import asyncio
from typing import Any, Dict

from fastapi import APIRouter, Depends, Request

from src.api.auth import require_auth
from src.api.machine_stats_routes import watch_for as machine_stats_watch_for
from src.config import settings
from src.core.db import connect as db_connect, db_path_for
from src.core.pack.cpu import PackCpuSampler, PackCpuWatch
from src.core.pack.cpu.watch import CACHE_SECONDS
from src.core.pack.machines import runtime as pack_runtime

router = APIRouter(prefix="/pack", tags=["pack-cpu"], dependencies=[Depends(require_auth)])


def _touch_pack() -> None:
    wired = pack_runtime.wiring()
    if wired is not None:
        wired.runtime.touch()


def watch_for(app_state: Any) -> PackCpuWatch:
    watch = getattr(app_state, "pack_cpu_watch", None)
    if watch is None:
        ms_watch = machine_stats_watch_for(app_state)
        db_path = db_path_for(settings.get_state_dir())
        sampler = PackCpuSampler(
            lambda: db_connect(db_path, create=False),
            machine_sampler=ms_watch.sampler,
            wiring_getter=pack_runtime.wiring,
        )
        watch = PackCpuWatch(sampler, touch_pack=_touch_pack)
        app_state.pack_cpu_watch = watch
    return watch


@router.get("/cpu")
async def get_pack_cpu(request: Request) -> Dict[str, Any]:
    """Pack-wide CPU breakdown by computer, agent, and secret-safe child processes, taking a viewer lease."""
    watch = watch_for(request.app.state)
    watch.touch()
    return await asyncio.to_thread(watch.sampler.read, CACHE_SECONDS)
