
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List, Optional, Set

import structlog

from src.core.session_chat import alerts as alerts_mod, states
from src.core.session_chat.ports import ROW_ARCHIVED, ROW_LISTED, ROW_MISSING, ChatRefused, Host, Row, RowStore, row_blocks_messages
from src.core.session_chat.switch import require_on

log = structlog.get_logger(__name__)

WAIT_LIMIT_SECONDS: float = 3600.0
HOLD_AWAITING_OK: str = "waiting_for_your_ok"
HOLD_BEHIND_WAITING: str = "behind_waiting_message"
REASON_DROPPED: str = "dropped_by_you"
FAIL_DELETED: str = "session_deleted"
LABEL_TIMEOUT_SECONDS: float = 10.0
_HIDDEN: Any = object()
UNFINISHED = frozenset({states.QUEUED, states.SENDING})
ENDED_MEMORY_SECONDS: float = 60.0


class Waiting:

    def __init__(self, store: RowStore, host: Host, notify: Callable[[str], None], clock: Callable[[], float], alerts: Any = alerts_mod) -> None:
        self._store, self._host, self._notify, self._clock, self.alerts = store, host, notify, clock, alerts
        self._raised: Set[str] = set()
        self._since: Dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._settle_lock = asyncio.Lock()
        self._background: Set["asyncio.Task[None]"] = set()
        self._ended: Dict[str, float] = {}
        self.on_returned: Callable[[], None] = lambda: None

    def started(self, row: Row) -> float:
        return float(self._since.get(row["id"]) or row.get("created_at") or 0.0)

    def expires_at(self, row: Row) -> float:
        return self.started(row) + WAIT_LIMIT_SECONDS

    @staticmethod
    def is_asking(row: Row) -> bool:
        return row.get("state") == states.QUEUED and row.get("reason") == HOLD_AWAITING_OK

    def is_expired(self, row: Row, now: float) -> bool:
        return self.is_asking(row) or (row.get("state") == states.QUEUED and now >= self.expires_at(row))

    async def mark_expired(self, session_uuid: Optional[str] = None, *, announce: bool = True) -> List[Row]:
        await self._end_gone_expired(session_uuid)
        async with self._lock:
            now = self._clock()
            marked = await self._mark([r for r in await asyncio.to_thread(self._store.queued, session_uuid) if r["reason"] != HOLD_AWAITING_OK and self.is_expired(r, now)])
        if announce:
            await self.announce(marked)
        return marked

    async def hold_for_owner(self, session_uuid: str) -> List[Row]:
        async with self._lock:
            marked = await self._mark([r for r in await asyncio.to_thread(self._store.queued, session_uuid)
                                       if r["reason"] != HOLD_AWAITING_OK and r["id"] not in self._since])
        await self.announce(marked)
        return marked

    async def has_released(self, session_uuid: str) -> bool:
        return any(r["id"] in self._since and r["reason"] != HOLD_AWAITING_OK for r in await asyncio.to_thread(self._store.queued, session_uuid))

    async def _mark(self, rows: List[Row]) -> List[Row]:
        moved = set(await asyncio.to_thread(self._store.set_status, [r["id"] for r in rows], states.QUEUED, reason=HOLD_AWAITING_OK, only_from=(states.QUEUED,)))
        marked = [{**r, "reason": HOLD_AWAITING_OK} for r in rows if r["id"] in moved]
        for uuid in sorted({row["session_uuid"] for row in marked}):
            self._notify(uuid)
        return marked

    async def release(self, row_id: str) -> bool:
        async with self._lock:
            moved = await asyncio.to_thread(self._store.set_status, [row_id], states.QUEUED, reason=None, only_from=(states.QUEUED,))
            if moved:
                self._since[row_id] = self._clock()
                await asyncio.to_thread(self._store.update, row_id, attempts=0)
        return bool(moved)

    def forget(self, row_id: str) -> None:
        self._since.pop(row_id, None)

    async def announce(self, rows: List[Row]) -> None:
        labels: Dict[str, Optional[str]] = {}
        for row in rows:
            if row["id"] in self._raised or not await self._still_asking(row["id"]):
                continue
            uuid = row["session_uuid"]
            if uuid not in labels:
                labels[uuid] = _HIDDEN if await self._blocked(uuid) else await self._label(uuid)
            if labels[uuid] is not _HIDDEN and await self._blocked(uuid):
                labels[uuid] = _HIDDEN
            if labels[uuid] is _HIDDEN or not await self._still_asking(row["id"]):
                continue
            if await self.alerts.is_open(row["id"]):
                self._raised.add(row["id"])
                continue
            if await self.alerts.raise_waiting(row["id"], uuid, labels[uuid]):
                self._raised.add(row["id"])
                if not await self._still_asking(row["id"]) or await self._blocked(uuid):
                    await self.withdraw(row["id"])

    async def _state(self, session_uuid: str) -> Optional[str]:
        return await self._host.row_state(session_uuid)

    async def _hidden(self, session_uuids: Set[str]) -> Set[str]:
        return {uuid for uuid in sorted(session_uuids) if await self._blocked(uuid)}

    async def _blocked(self, session_uuid: str) -> bool:
        return await self._rule(session_uuid, await self._state(session_uuid))

    async def _rule(self, session_uuid: str, state: Optional[str]) -> bool:
        ended = self._ended.get(session_uuid)
        just_ended = ended is not None and abs(self._clock() - ended) < ENDED_MEMORY_SECONDS
        return await row_blocks_messages(self._host, session_uuid, state, just_ended=just_ended)

    async def session_ended(self, session_uuid: str) -> None:
        now = self._clock()
        self._ended = {uuid: at for uuid, at in self._ended.items() if abs(now - at) < ENDED_MEMORY_SECONDS}
        self._ended[session_uuid] = now
        if await asyncio.to_thread(self._store.queued, session_uuid) and await self._blocked(session_uuid):
            await self.session_listing_changed(session_uuid)

    def session_started(self, session_uuid: str) -> None:
        self._ended.pop(session_uuid, None)

    async def _still_asking(self, row_id: str) -> bool:
        try:
            require_on()
        except ChatRefused:
            return False
        row = await asyncio.to_thread(self._store.get, row_id)
        return row is not None and self.is_asking(row)

    async def withdraw(self, row_id: str) -> None:
        self._raised.discard(row_id)
        await self.alerts.withdraw(row_id)

    async def sync(self) -> None:
        if not self._raised:
            return
        asking = {row["id"] for row in await asyncio.to_thread(self._store.awaiting, HOLD_AWAITING_OK)}
        for row_id in sorted(self._raised - asking):
            await self.withdraw(row_id)

    async def end_gone(self, session_uuid: str) -> bool:
        if await self._state(session_uuid) != ROW_MISSING:
            return False
        rows = await asyncio.to_thread(self._store.for_session, session_uuid, frozenset({states.QUEUED, states.SENDING}))
        moved = await asyncio.to_thread(self._store.set_status, [r["id"] for r in rows], states.FAILED, reason=FAIL_DELETED,
                                        only_from=(states.QUEUED, states.SENDING))
        for row_id in moved:
            self.forget(row_id)
            await self.withdraw(row_id)
        if moved:
            self._notify(session_uuid)
        return True

    async def _end_gone_expired(self, session_uuid: Optional[str]) -> None:
        now = self._clock()
        due = {r["session_uuid"] for r in await asyncio.to_thread(self._store.queued, session_uuid) if self.is_expired(r, now)}
        for uuid in sorted(due):
            await self.end_gone(uuid)

    async def restore(self) -> None:
        await self.mark_expired(None, announce=False)

    def settle_soon(self) -> None:
        task = asyncio.get_running_loop().create_task(self.settle_start())
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        task.add_done_callback(_log_failed)

    async def settle_start(self) -> None:
        async with self._settle_lock:
            await self._end_gone_expired(None)
            await self.announce(await asyncio.to_thread(self._store.awaiting, HOLD_AWAITING_OK))
            asking = await asyncio.to_thread(self._store.awaiting, HOLD_AWAITING_OK)
            hidden = await self._hidden({row["session_uuid"] for row in asking})
            keep = {row["id"] for row in asking if row["session_uuid"] not in hidden}
            await self.alerts.withdraw_stale(keep)
            self._raised &= keep

    async def session_listing_changed(self, session_uuid: str) -> bool:
        if not await asyncio.to_thread(self._store.queued, session_uuid):
            return False
        state = await self._state(session_uuid)
        if state == ROW_ARCHIVED:
            self._host.forget_listing()
        if state == ROW_MISSING:
            await self.end_gone(session_uuid)
        elif state == ROW_ARCHIVED and await self._rule(session_uuid, state):
            await self.take_down(session_uuid)
        elif state in (ROW_LISTED, ROW_ARCHIVED):
            await self.mark_expired(session_uuid)
            await self.announce([r for r in await asyncio.to_thread(self._store.awaiting, HOLD_AWAITING_OK) if r["session_uuid"] == session_uuid])
        return state == ROW_LISTED

    async def take_down(self, session_uuid: str) -> None:
        for row in await asyncio.to_thread(self._store.awaiting, HOLD_AWAITING_OK):
            if row["session_uuid"] == session_uuid:
                await self.withdraw(row["id"])

    async def suspend(self) -> None:
        await self.alerts.withdraw_stale([])
        self._raised.clear()

    async def next_expiry(self) -> Optional[float]:
        rows: List[Row] = []
        for uuid in await asyncio.to_thread(self._store.sessions_with, UNFINISHED):
            rows += await asyncio.to_thread(self._store.for_session, uuid, UNFINISHED)
        for row_id in sorted(set(self._since) - {r["id"] for r in rows}):
            row = await asyncio.to_thread(self._store.get, row_id)
            if row is None or row["state"] not in UNFINISHED:
                self.forget(row_id)
        now = self._clock()
        coming = [self.expires_at(r) for r in rows if r["reason"] != HOLD_AWAITING_OK and (r["state"] == states.QUEUED or self.expires_at(r) > now)]
        return min(coming) if coming else None

    async def _label(self, session_uuid: str) -> Optional[str]:
        try:
            return await asyncio.wait_for(self._host.label(session_uuid), LABEL_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001
            log.warning("session_chat_label_unread", error_type=type(exc).__name__)
            return None


MIN_EXPIRY_DELAY: float = 0.05


class ExpiryTimer:

    def __init__(self, waiting: Waiting, clock: Callable[[], float], require_on: Callable[[], None]) -> None:
        self._waiting, self._clock, self._require_on = waiting, clock, require_on
        self._handle: Optional[asyncio.TimerHandle] = None
        self._generation: int = 0
        waiting.on_returned = self.arm

    def arm(self) -> None:
        try:
            task = asyncio.get_running_loop().create_task(self.rearm())
        except RuntimeError:
            return
        task.add_done_callback(_log_failed)

    async def rearm(self) -> None:
        self._generation += 1
        mine = self._generation
        self._cancel()
        try:
            self._require_on()
        except ChatRefused:
            return
        when = await self._waiting.next_expiry()
        if mine != self._generation:
            return
        self._cancel()
        if when is not None:
            self._handle = asyncio.get_running_loop().call_later(max(MIN_EXPIRY_DELAY, when - self._clock()), self._due)

    def _cancel(self) -> None:
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None

    def stop(self) -> None:
        self._generation += 1
        self._cancel()

    def pending(self) -> bool:
        return self._handle is not None

    def _due(self) -> None:
        self._handle = None
        asyncio.get_running_loop().create_task(self.sweep()).add_done_callback(_log_failed)

    async def sweep(self) -> List[Row]:
        try:
            self._require_on()
        except ChatRefused:
            return []
        marked = await self._waiting.mark_expired(None)
        await self.rearm()
        return marked


def _log_failed(task: "asyncio.Task[Any]") -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("session_chat_expiry_failed", error_type=type(task.exception()).__name__)
