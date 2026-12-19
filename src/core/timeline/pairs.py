
from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, Optional

from src.core.attention.transcript_facts import TranscriptFacts

MAX_PAIRS: int = 512


REASON_RACED, REASON_ERROR = "raced", "error"


@dataclass(eq=False)
class Pair:

    legacy: TranscriptFacts
    fold: Optional[TranscriptFacts]
    size: int
    floor_day: Optional[str] = None
    reason: str = REASON_RACED

    @property
    def raced(self) -> bool:
        return self.fold is None


class PairBook:

    def __init__(self, limit: int = MAX_PAIRS) -> None:
        self._pairs: "OrderedDict[int, Pair]" = OrderedDict()
        self._by_fold: Dict[int, Pair] = {}
        self._limit = limit
        self._lock = threading.Lock()

    def _put(self, pair: Pair) -> None:
        with self._lock:
            self._forget(self._pairs.get(id(pair.legacy)))
            self._pairs[id(pair.legacy)] = pair
            if pair.fold is not None:
                self._by_fold[id(pair.fold)] = pair
            self._pairs.move_to_end(id(pair.legacy))
            while len(self._pairs) > self._limit:
                self._forget(self._pairs.popitem(last=False)[1])

    def _forget(self, pair: Optional[Pair]) -> None:
        if pair is not None and pair.fold is not None:
            self._by_fold.pop(id(pair.fold), None)

    def file(self, legacy: TranscriptFacts, fold: TranscriptFacts, size: int) -> None:
        self._put(Pair(legacy, fold, size))

    def mark_raced(self, legacy: TranscriptFacts, size: int, reason: str = REASON_RACED) -> None:
        self._put(Pair(legacy, None, size, reason=reason))

    def find(self, legacy: object) -> Optional[Pair]:
        with self._lock:
            pair = self._pairs.get(id(legacy))
            if pair is None or pair.legacy is not legacy:
                return None
            self._pairs.move_to_end(id(legacy))
            return pair

    def find_twin(self, facts: object) -> Optional[Pair]:
        with self._lock:
            pair = self._pairs.get(id(facts))
            if pair is not None and pair.legacy is facts:
                self._pairs.move_to_end(id(facts))
                return pair
            pair = self._by_fold.get(id(facts))
            if pair is None or pair.fold is not facts:
                return None
            self._pairs.move_to_end(id(pair.legacy))
            return pair

    def clear(self) -> None:
        with self._lock:
            self._pairs.clear()
            self._by_fold.clear()
