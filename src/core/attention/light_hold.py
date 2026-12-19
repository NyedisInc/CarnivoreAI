
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Iterable, Optional

from src.core.attention.evidence import STATE_UNKNOWN, AttentionVerdict

if TYPE_CHECKING:
    from src.core.attention.watcher import Observation, WatchTarget

HOLD_SECONDS = 6.0

MAX_KEYS = 1024


@dataclass(frozen=True)
class HeldLight:

    verdict: AttentionVerdict
    left: float


@dataclass
class _Memory:

    light: Optional[AttentionVerdict]
    identity: Optional[tuple]
    seen_at: float
    refused_since: Optional[float] = None


def _same_identity(old: Optional[tuple], new: Optional[tuple]) -> bool:
    if old is None or new is None:
        return True
    return len(old) == len(new) and all(a is None or b is None or a == b for a, b in zip(old, new))


class LightHold:

    def __init__(self, *, clock: Callable[[], float] = time.monotonic, hold_seconds: float = HOLD_SECONDS,
                 max_keys: int = MAX_KEYS) -> None:
        self._clock = clock
        self._hold = hold_seconds
        self._max = max_keys
        self._memory: "OrderedDict[str, _Memory]" = OrderedDict()

    def hold(self, target: "WatchTarget", observation: "Observation") -> Optional[HeldLight]:
        verdict, now = observation.verdict, self._clock()
        key, identity = str(target.key), getattr(observation.evidence, "identity", None)
        memory = self._memory.get(key)
        if memory is not None and not _same_identity(memory.identity, identity):
            memory = None
        if not verdict.rest_unconfirmed:
            self._remember(key, verdict, identity, now)
            return None
        if memory is None or memory.light is None or (memory.refused_since is None and now - memory.seen_at > self._hold):
            self._memory.pop(key, None)
            return None
        self._memory.move_to_end(key)
        if memory.refused_since is None:
            memory.refused_since = now
        left = self._hold - (now - memory.refused_since)
        if left <= 0:
            return None
        return HeldLight(replace(memory.light, detail="holding the last light while the transcript confirms the turn end: " + memory.light.detail), left)

    def forget(self, key: str) -> None:
        self._memory.pop(str(key), None)

    def retain(self, live_keys: Iterable[str]) -> None:
        live = set(live_keys)
        for key in [k for k in self._memory if k not in live]:
            del self._memory[key]

    def _remember(self, key: str, verdict: AttentionVerdict, identity: Optional[tuple], now: float) -> None:
        light = None if verdict.state == STATE_UNKNOWN else verdict
        self._memory[key] = _Memory(light, identity, now)
        self._memory.move_to_end(key)
        while len(self._memory) > self._max:
            self._memory.popitem(last=False)
