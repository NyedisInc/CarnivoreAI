
from __future__ import annotations

import time
from typing import Callable, Optional

from src.core.resource_push import notifier
from src.core.resource_push.topics import CLIENT_BUILD


class ClientBuildWatch:

    def __init__(self, read_key: Callable[[], str], *, every_s: float = 0.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._read_key = read_key
        self._every_s = every_s
        self._clock = clock
        self._next_read = float("-inf")
        self._last: Optional[str] = None

    def check(self) -> bool:
        now = self._clock()
        if now < self._next_read:
            return False
        self._next_read = now + self._every_s
        key = self._read_key()
        if not key:
            return False
        previous, self._last = self._last, key
        if previous is None or previous == key:
            return False
        notifier.notify(CLIENT_BUILD)
        return True
