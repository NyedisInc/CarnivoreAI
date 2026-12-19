
from __future__ import annotations

import threading
from collections import Counter
from typing import Dict

from src.core.attention.transcript_facts import TranscriptFacts
from src.core.timeline import hot
from src.core.timeline.pairs import REASON_ERROR

REASON_NOT_INDEXED, REASON_BEHIND, REASON_FOLD_ERROR = "not_indexed", "index_behind", "fold_error"


class FallbackCounts:

    def __init__(self) -> None:
        self._counts: Counter[str] = Counter()
        self._lock = threading.Lock()

    def add(self, reason: str) -> None:
        with self._lock:
            self._counts[reason] += 1

    def drain(self) -> Dict[str, int]:
        with self._lock:
            taken, self._counts = dict(self._counts), Counter()
        return taken


FALLBACKS = FallbackCounts()


def select_facts(legacy: TranscriptFacts) -> TranscriptFacts:
    if hot.status_source() != hot.SOURCE_FOLD:
        return legacy
    if not hot.shadow_enabled():
        return legacy
    pair = hot.PAIRS.find(legacy)
    if pair is None:
        FALLBACKS.add(REASON_NOT_INDEXED)
        return legacy
    if pair.fold is None:
        FALLBACKS.add(REASON_FOLD_ERROR if pair.reason == REASON_ERROR else REASON_BEHIND)
        return legacy
    return pair.fold
