
from __future__ import annotations

import time
from typing import Callable

from src.core.app_alerts import constants as alert_const
from src.core.app_alerts import service as alerts

FREE_WRONG = 20
PAUSES_S = (15.0, 30.0, 60.0, 120.0)
QUIET_S = 3600.0

ALERT_KEY = "sign_in.guessing"
ALERT_SOURCE = "sign_in"


class WrongCodeBudget:

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self.reset()

    def reset(self) -> None:
        self._count, self._last, self._until = 0, 0.0, 0.0

    def wait_s(self) -> float:
        return max(0.0, self._until - self._clock())

    def wrong(self) -> bool:
        now = self._clock()
        if self._count and now - self._last >= QUIET_S:
            self._count = 0
        self._count, self._last = self._count + 1, now
        if self._count >= FREE_WRONG:
            self._until = now + PAUSES_S[min(self._count - FREE_WRONG, len(PAUSES_S) - 1)]
        return self._count == FREE_WRONG


budget = WrongCodeBudget()


def raise_guessing_alert() -> None:
    alerts.raise_alert(ALERT_KEY, source=ALERT_SOURCE, severity=alert_const.SEV_WARN,
                       title_key="app_alert.sign_in.guessing.title", detail_key="app_alert.sign_in.guessing.detail",
                       sticky=True, auto_resolve=False)
