
from __future__ import annotations

import asyncio
from typing import Callable, Dict, Optional, Tuple

import structlog

log = structlog.get_logger(__name__)

DRAFT_RETRY_DELAYS: Tuple[float, ...] = (20, 60, 180, 600)


class DraftRetry:

    def __init__(self, wake: Callable[[str], None], delays: Tuple[float, ...] = DRAFT_RETRY_DELAYS) -> None:
        self._wake = wake
        self._delays = delays
        self._closed = False
        self._state: Dict[str, Tuple[int, Optional[asyncio.TimerHandle]]] = {}

    def arm(self, item_id: str, key: str) -> None:
        taken, pending = self._state.get(item_id, (0, None))
        if self._closed or taken >= len(self._delays):
            self._state.pop(item_id, None)
            return
        if pending is not None:
            return
        handle = asyncio.get_running_loop().call_later(self._delays[taken], self._fire, item_id, key)
        self._state[item_id] = (taken + 1, handle)

    def _fire(self, item_id: str, key: str) -> None:
        taken, _ = self._state.get(item_id, (0, None))
        self._state[item_id] = (taken, None)
        self._wake(key)

    def clear(self, item_id: str) -> None:
        _, pending = self._state.pop(item_id, (0, None))
        if pending is not None:
            pending.cancel()

    def close(self) -> None:
        self._closed = True
        for _, pending in self._state.values():
            if pending is not None:
                pending.cancel()
        self._state.clear()
