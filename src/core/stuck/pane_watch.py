
from __future__ import annotations

import hashlib
import threading
from datetime import datetime
from typing import Dict, Iterable, Optional, Tuple

from src.core.attention.pane_markers import detect_resting_prompt


class PaneWatch:

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: Dict[str, Tuple[str, datetime]] = {}

    def note_busy(self, session_id: str, busy: Optional[bool]) -> None:
        if busy is not True:
            with self._lock:
                self._seen.pop(session_id, None)

    def record(self, session_id: str, text: Optional[str], now: datetime, *, claude: bool = True) -> None:
        if text is None or (claude and detect_resting_prompt(text.splitlines()) is True):
            with self._lock:
                self._seen.pop(session_id, None)
            return
        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        with self._lock:
            held = self._seen.get(session_id)
            if held is None or held[0] != digest:
                self._seen[session_id] = (digest, now)

    def unchanged_since(self, session_id: str) -> Optional[datetime]:
        with self._lock:
            held = self._seen.get(session_id)
        return held[1] if held else None

    def unchanged_digest(self, session_id: str) -> Optional[str]:
        with self._lock:
            held = self._seen.get(session_id)
        return held[0] if held else None

    def retain(self, session_ids: Iterable[str]) -> None:
        keep = set(session_ids)
        with self._lock:
            self._seen = {k: v for k, v in self._seen.items() if k in keep}
