
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Optional

import structlog

from src.core.session_delivery import input_lock
from src.core.session_delivery.send_guard import SendStalledError

log = structlog.get_logger(__name__)

SEND_WINDOW_CAP_SECONDS: float = 25.0
ABORT_STOP_GRACE_SECONDS: float = 1.0
CANCEL_UNWIND_SECONDS: float = 1.0


@dataclass
class SendProgress:

    pasting: bool = False


async def _cancel(task: "asyncio.Future[None]") -> None:
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=CANCEL_UNWIND_SECONDS)
    if not done:
        log.warning("send_cancel_did_not_unwind", seconds=CANCEL_UNWIND_SECONDS)
    elif not task.cancelled():
        task.exception()


async def run_capped(window: input_lock.SendWindow, work: Awaitable[None], progress: SendProgress, *,
                     cap: Optional[float] = None, grace: Optional[float] = None) -> None:
    cap = SEND_WINDOW_CAP_SECONDS if cap is None else cap
    grace = ABORT_STOP_GRACE_SECONDS if grace is None else grace
    task = asyncio.ensure_future(work)
    abort_seen = asyncio.ensure_future(window.abort_event.wait())
    try:
        done, _ = await asyncio.wait({task, abort_seen}, timeout=cap, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            return task.result()
        if abort_seen in done:
            done, _ = await asyncio.wait({task}, timeout=grace)
            if task in done:
                return task.result()
        else:
            window.abort(input_lock.REASON_SEND_TIMEOUT)
        reason = window.abort_reason or input_lock.REASON_SEND_TIMEOUT
        log.error("send_window_cut_off", tmux_session=window.tmux_name, reason=reason, pasted=progress.pasting)
        await _cancel(task)
        raise SendStalledError(reason, pasted=progress.pasting)
    finally:
        abort_seen.cancel()
        if not task.done():
            task.cancel()
