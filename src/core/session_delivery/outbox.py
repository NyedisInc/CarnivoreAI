
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

import structlog

from src.core.session_delivery import port

log = structlog.get_logger(__name__)

STATUS_HELD: str = "held"
STATUS_FAILED: str = "failed"
UNCERTAIN_REASON: str = "delivery_uncertain"

DrainFn = Callable[[str], Awaitable[None]]
Outcome = Tuple[str, str]


class OutboxStore(Protocol):

    def set_status(self, row_ids: Sequence[str], status: str, *, reason: Optional[str] = None, batch_id: Optional[str] = None,
                   only_from: Sequence[str] = ()) -> List[str]:
        ...


def classify_refusal(refusal: port.DeliveryRefused) -> Outcome:
    kind = port.disposition(refusal)
    if kind == port.DISPOSITION_HELD:
        return STATUS_HELD, refusal.code
    return STATUS_FAILED, UNCERTAIN_REASON if kind == port.DISPOSITION_UNCERTAIN else refusal.code


class Outbox:

    def __init__(self, drain: DrainFn, store: OutboxStore, *, sending: str, claimable: Sequence[str]) -> None:
        self._drain, self._store = drain, store
        self._sending, self._claimable = sending, tuple(claimable)
        self._tasks: Dict[str, asyncio.Task] = {}
        self._again: set = set()


    def wake(self, key: str) -> None:
        self._start(key)


    async def claim(self, row_ids: Sequence[str], **extra: Any) -> List[str]:
        return await asyncio.to_thread(self._store.set_status, list(row_ids), self._sending, only_from=self._claimable, **extra)

    async def settle(self, row_ids: Sequence[str], status: str, *, reason: Optional[str] = None) -> List[str]:
        return await asyncio.to_thread(self._store.set_status, list(row_ids), status, reason=reason)

    async def hold(self, row_ids: Sequence[str], reason: str) -> List[str]:
        return await asyncio.to_thread(self._store.set_status, list(row_ids), STATUS_HELD, reason=reason, only_from=self._claimable)

    async def send(self, adapter: port.DeliveryAdapter, session_id: str, item: port.SessionInput) -> Optional[Outcome]:
        try:
            await port.deliver(adapter, session_id, item)
        except port.DeliveryRefused as refusal:
            return classify_refusal(refusal)
        except (OSError, RuntimeError, ValueError) as exc:
            log.warning("outbox_delivery_failed", session_id=session_id, error_type=type(exc).__name__)
            return STATUS_FAILED, UNCERTAIN_REASON
        return None

    def close(self) -> None:
        for task in self._tasks.values():
            task.cancel()


    def _start(self, key: str) -> None:
        current = self._tasks.get(key)
        if current is not None and not current.done():
            self._again.add(key)
            return
        task = asyncio.create_task(self._run(key))
        self._tasks[key] = task
        task.add_done_callback(self._done)

    async def _run(self, key: str) -> None:
        while True:
            self._again.discard(key)
            await self._drain(key)
            if key not in self._again:
                return

    @staticmethod
    def _done(task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            log.warning("outbox_drain_failed", error_type=type(task.exception()).__name__)
