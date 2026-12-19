
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, Optional, Set, Tuple

import structlog

from src.core.screens.skeleton import skeleton_hash, skeleton_of
from src.core.screens.store import NewScreenStore
from src.core.screens.triggers import TRIGGER_WAITING_NO_DIALOG, triggers_for

logger = structlog.get_logger()

PASSES_BEFORE_FILING: int = 3

ALERTS_PER_HOUR: int = 3
_HOUR_SECONDS: float = 3600.0

Submit = Callable[..., None]

Alert = Callable[[str, str, str], None]


class NewScreenCapture:

    def __init__(self, store: NewScreenStore, *, submit: Submit, alert: Alert, alerts_on: Callable[[], bool],
                 monotonic: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._store = store
        self._submit = submit
        self._alert = alert
        self._alerts_on = alerts_on
        self._mono = monotonic
        self._now = now
        self._runs: Dict[Tuple[str, str], Tuple[tuple, int]] = {}
        self._filed: Set[Tuple[str, tuple, str]] = set()
        self._alerted_at: list = []
        self._lock = threading.Lock()

    def observe(self, session_id: str, instance: tuple, text: Optional[str], evidence: Any) -> None:
        active = triggers_for(evidence) if text and text.strip() else ()
        to_file = []
        with self._lock:
            for key in [k for k in self._runs if k[0] == session_id and k[1] not in active]:
                del self._runs[key]
            for trigger in active:
                held = self._runs.get((session_id, trigger))
                count = held[1] + 1 if held is not None and held[0] == instance else 1
                self._runs[(session_id, trigger)] = (instance, count)
                if count == PASSES_BEFORE_FILING and (session_id, instance, trigger) not in self._filed:
                    self._filed.add((session_id, instance, trigger))
                    to_file.append(trigger)
        for trigger in to_file:
            self._file(session_id, trigger, getattr(evidence, "agent_family", None) or "undetermined", text or "")

    def _file(self, session_id: str, trigger: str, family: str, text: str) -> None:
        if trigger == TRIGGER_WAITING_NO_DIALOG:
            logger.warning("waiting_record_without_known_dialog", session_id=session_id, family=family,
                           passes=PASSES_BEFORE_FILING,
                           hint="claude's record says it waits on a human and the screen shows no known dialog; "
                                "the CLI may have restyled a screen (see the filed skeleton)")
        skeleton = skeleton_of(text)
        if not skeleton:
            return
        self._submit(self._record, skeleton_hash(skeleton), skeleton, trigger, family)

    def _record(self, digest: str, skeleton: str, trigger: str, family: str) -> None:
        try:
            is_new = self._store.record(digest, skeleton, trigger, family, self._now())
        except (sqlite3.Error, OSError) as exc:
            logger.warning("new_screen_store_failed", trigger=trigger, family=family, error=type(exc).__name__)
            return
        if not is_new:
            return
        logger.info("new_screen_filed", trigger=trigger, family=family, skeleton_hash=digest)
        if not self._alerts_on():
            return
        mono = self._mono()
        with self._lock:
            self._alerted_at[:] = [t for t in self._alerted_at if mono - t < _HOUR_SECONDS]
            allowed = len(self._alerted_at) < ALERTS_PER_HOUR
            if allowed:
                self._alerted_at.append(mono)
        if allowed:
            self._alert(digest, trigger, family)

    def retain(self, live_session_ids: Iterable[str]) -> None:
        live = set(live_session_ids)
        with self._lock:
            for key in [k for k in self._runs if k[0] not in live]:
                del self._runs[key]
            self._filed = {f for f in self._filed if f[0] in live}
