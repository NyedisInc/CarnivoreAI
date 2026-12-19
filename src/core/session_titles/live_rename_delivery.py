
from __future__ import annotations

import asyncio
import time
from contextvars import ContextVar
from typing import Awaitable, Callable, Optional

import structlog

from src.core.attention.evidence import STATE_DONE_IDLE
from src.core.session_titles.live_rename import (
    BOX_DRAFT,
    BOX_EMPTY,
    FAMILY_CLAUDE,
    LiveRenameFailed,
    LiveRenameNotReady,
    LiveRenameQueue,
    LiveRenameUnreachable,
    PendingLiveRename,
    prompt_box_state,
    rename_command,
)

logger = structlog.get_logger()

DELIVERY_TIMEOUT_SECONDS: float = 60.0

class _WriteMark:

    def __init__(self) -> None:
        self.started = False


_WRITE_MARK: ContextVar[Optional[_WriteMark]] = ContextVar("live_rename_write_mark", default=None)


def mark_write_started() -> None:
    mark = _WRITE_MARK.get()
    if mark is not None:
        mark.started = True


OUTCOME_NOT_DUE: str = "not_due"
OUTCOME_NOT_CLAUDE: str = "not_claude"
OUTCOME_NOT_IDLE: str = "not_idle"
OUTCOME_OWNER_TYPING: str = "owner_typing"
OUTCOME_UNREACHABLE: str = "unreachable"
OUTCOME_BOX_DRAFT: str = "box_draft"
OUTCOME_BOX_UNREAD: str = "box_unread"
OUTCOME_REFUSED: str = "refused"
OUTCOME_FAILED: str = "failed"
OUTCOME_TIMED_OUT_UNWRITTEN: str = "timed_out_unwritten"
OUTCOME_DELIVERED: str = "delivered"

CaptureFn = Callable[[str], Awaitable[Optional[str]]]
SendFn = Callable[[str, str], Awaitable[None]]
TypedRecentlyFn = Callable[[str], bool]
DeliveredFn = Callable[[PendingLiveRename, Optional[str]], None]


def _ignore_delivery(pending: PendingLiveRename, previous_name: Optional[str]) -> None:
    pass


def _never_typed(session_id: str) -> bool:
    return False


class LiveRenameDeliverer:

    def __init__(self, queue: LiveRenameQueue, capture: CaptureFn, send: SendFn,
                 typed_recently: TypedRecentlyFn = _never_typed, on_delivered: DeliveredFn = _ignore_delivery) -> None:
        self._queue, self._capture, self._send, self._typed_recently = queue, capture, send, typed_recently
        self._on_delivered = on_delivered

    def wants_attempt(self, session_id: str, *, state: str, stale: bool = False, now: Optional[float] = None) -> bool:
        if stale or state != STATE_DONE_IDLE:
            return False
        if self._queue.due(session_id, time.time() if now is None else now) is None:
            return False
        return not self._typed_recently(session_id)

    async def attempt(self, session_id: str, *, state: str, family: Optional[str], stale: bool = False,
                      now: Optional[float] = None) -> str:
        clock = time.time() if now is None else now
        pending = self._queue.due(session_id, clock)
        if pending is None:
            return OUTCOME_NOT_DUE
        if family != FAMILY_CLAUDE:
            self._queue.drop_undelivered(pending, "not_a_claude_session" if family else "agent_family_unknown", push=True)
            return OUTCOME_NOT_CLAUDE
        if stale or state != STATE_DONE_IDLE:
            return OUTCOME_NOT_IDLE
        if self._typed_recently(session_id):
            logger.debug("live_rename_waiting", session_id=session_id, reason="owner_typing")
            return OUTCOME_OWNER_TYPING
        self._queue.begin(pending, clock)
        mark = _WriteMark()
        token = _WRITE_MARK.set(mark)
        try:
            return await asyncio.wait_for(self._deliver(pending), timeout=DELIVERY_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            return self._timed_out(pending, mark)
        finally:
            _WRITE_MARK.reset(token)
            self._queue.end(session_id)

    async def _deliver(self, pending: PendingLiveRename) -> str:
        box = prompt_box_state(await self._capture(pending.session_id))
        if box != BOX_EMPTY:
            logger.debug("live_rename_waiting", session_id=pending.session_id, box=box)
            return OUTCOME_BOX_DRAFT if box == BOX_DRAFT else OUTCOME_BOX_UNREAD
        try:
            await self._send(pending.session_id, rename_command(pending.name))
        except LiveRenameNotReady as refused:
            logger.info("live_rename_refused", session_id=pending.session_id, code=refused.code, note="stays pending")
            return OUTCOME_REFUSED
        except LiveRenameUnreachable as unreachable:
            logger.info("live_rename_unreachable", session_id=pending.session_id, code=unreachable.code,
                        pane_runs_claude=unreachable.pane_runs_claude, note="dropped: this refusal never clears")
            self._queue.drop_undelivered(pending, f"unreachable:{unreachable.code}",
                                         push=not unreachable.pane_runs_claude)
            return OUTCOME_UNREACHABLE
        except LiveRenameFailed as failed:
            logger.warning("live_rename_failed", session_id=pending.session_id, code=failed.code,
                           note="dropped: a retry could type the command twice; nothing pushed into the live claude")
            self._fail(pending)
            return OUTCOME_FAILED
        logger.info("live_rename_delivered", session_id=pending.session_id, source=pending.source)
        previous_name = self._queue.held_from(pending.session_id)
        self._queue.delivered(pending)
        self._on_delivered(pending, previous_name)
        return OUTCOME_DELIVERED

    def _timed_out(self, pending: PendingLiveRename, mark: _WriteMark) -> str:
        if not mark.started:
            logger.info("live_rename_timed_out_unwritten", session_id=pending.session_id,
                        timeout_seconds=DELIVERY_TIMEOUT_SECONDS, note="nothing was written; stays pending")
            return OUTCOME_TIMED_OUT_UNWRITTEN
        logger.warning("live_rename_timed_out", session_id=pending.session_id, timeout_seconds=DELIVERY_TIMEOUT_SECONDS,
                       note="dropped as send_failed: text may be in the box; nothing pushed into the live claude")
        self._fail(pending)
        return OUTCOME_FAILED

    def _fail(self, pending: PendingLiveRename) -> None:
        self._queue.note_typed(pending.session_id, pending.name)
        self._queue.drop_undelivered(pending, "send_failed", push=False)
