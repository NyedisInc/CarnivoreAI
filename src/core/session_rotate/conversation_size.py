
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import structlog

logger = structlog.get_logger(__name__)

SIZE_TTL_SECONDS: float = 30.0
MAX_REMEMBERED: int = 512


class ConversationSizeCache:

    def __init__(self, clock: Callable[[], float] = time.monotonic, ttl: float = SIZE_TTL_SECONDS) -> None:
        self._clock, self._ttl = clock, ttl
        self._sizes: Dict[str, Tuple[float, Optional[int]]] = {}
        self._lock = threading.Lock()

    def size(self, path: Optional[Path]) -> Optional[int]:
        if path is None:
            return None
        key, now = str(path), self._clock()
        with self._lock:
            held = self._sizes.get(key)
            if held is not None and now - held[0] < self._ttl:
                return held[1]
        try:
            measured: Optional[int] = path.stat().st_size
        except OSError as exc:
            logger.debug("conversation_size_unreadable", path=key, error=str(exc))
            measured = None
        with self._lock:
            if len(self._sizes) >= MAX_REMEMBERED:
                self._sizes.clear()
            self._sizes[key] = (now, measured)
        return measured
