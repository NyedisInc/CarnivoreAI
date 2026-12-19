
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List

import structlog

from src.core.attention.evidence import NO_AGENT_REASONS, STATE_UNKNOWN
from src.core.state_audit.store import Shape, StateAuditStore, read_days

logger = structlog.get_logger()

FLUSH_SECONDS: float = 60.0

FAMILY_UNDETERMINED = "undetermined"

Submit = Callable[..., None]


@dataclass(frozen=True)
class OpenUnknown:

    reason: str
    tier: str
    family: str
    since: float
    started: datetime


class StateAudit:

    def __init__(self, store: StateAuditStore, *, submit: Submit, monotonic: Callable[[], float] = time.monotonic,
                 flush_seconds: float = FLUSH_SECONDS) -> None:
        self._store = store
        self._submit = submit
        self._mono = monotonic
        self._flush_seconds = flush_seconds
        self._lock = threading.Lock()
        self._pending: Dict[str, Dict[Shape, int]] = {}
        self._open: Dict[str, OpenUnknown] = {}
        self._last_flush = monotonic()

    def observe(self, session_id: str, observation: Any) -> None:
        verdict, evidence = getattr(observation, "painted", observation.verdict), observation.evidence
        family = getattr(evidence, "agent_family", None) or FAMILY_UNDETERMINED
        shape: Shape = (verdict.state, verdict.reason, verdict.tier, family)
        day = observation.observed_at.astimezone(timezone.utc).date().isoformat()
        with self._lock:
            counts = self._pending.setdefault(day, {})
            counts[shape] = counts.get(shape, 0) + 1
            was = self._open.get(session_id)
            unmeasured = verdict.state == STATE_UNKNOWN and verdict.reason not in NO_AGENT_REASONS
            if unmeasured and was is None:
                self._open[session_id] = OpenUnknown(
                    verdict.reason, verdict.tier, family, self._mono(), observation.observed_at)
                logger.info("session_unknown_entered", session_id=session_id, reason=verdict.reason,
                            tier=verdict.tier, family=family)
            elif not unmeasured and was is not None:
                del self._open[session_id]
                self._log_exit(session_id, was, "left", verdict.state)

    def _log_exit(self, session_id: str, was: OpenUnknown, how: str, now_state: str) -> None:
        logger.info("session_unknown_exited", session_id=session_id, reason=was.reason, tier=was.tier,
                    family=was.family, duration_seconds=round(self._mono() - was.since, 1), ended=how,
                    now_state=now_state)

    def end_pass(self, live_session_ids: Iterable[str]) -> None:
        live = set(live_session_ids)
        with self._lock:
            for session_id in [s for s in self._open if s not in live]:
                self._log_exit(session_id, self._open.pop(session_id), "gone", "gone")
            due = self._mono() - self._last_flush >= self._flush_seconds and any(self._pending.values())
            batch, self._pending = (self._pending, {}) if due else ({}, self._pending)
            if due:
                self._last_flush = self._mono()
        for day, counts in batch.items():
            self._submit(self._write, day, counts)

    def _write(self, day: str, counts: Dict[Shape, int]) -> None:
        try:
            self._store.add_counts(day, counts)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("state_audit_write_failed", day=day, error=type(exc).__name__)
            with self._lock:
                held = self._pending.setdefault(day, {})
                for shape, n in counts.items():
                    held[shape] = held.get(shape, 0) + n

    def open_unknowns(self) -> List[Dict[str, Any]]:
        now = self._mono()
        with self._lock:
            return [{"session_id": sid, "reason": o.reason, "tier": o.tier, "family": o.family,
                     "seconds": round(now - o.since, 1)} for sid, o in self._open.items()]

    def report(self, days: int, path: Any) -> Dict[str, Any]:
        stored = read_days(path, days)
        with self._lock:
            pending = {day: dict(counts) for day, counts in self._pending.items()}
        by_day: Dict[str, Dict[Shape, int]] = {}
        for entry in stored:
            by_day[entry["day"]] = {  # type: ignore[index]
                (r["state"], r["reason"], r["tier"], r["family"]): r["count"] for r in entry["rows"]}  # type: ignore[union-attr]
        for day, counts in pending.items():
            merged = by_day.setdefault(day, {})
            for shape, n in counts.items():
                merged[shape] = merged.get(shape, 0) + n
        out = [{"day": day, "rows": [dict(zip(("state", "reason", "tier", "family"), shape), count=n)
                                     for shape, n in sorted(rows.items(), key=lambda kv: -kv[1])]}
               for day, rows in sorted(by_day.items(), reverse=True)][:days]
        return {"days": out, "open_unknown": self.open_unknowns()}


def build_state_audit(state_dir: Callable[[], Any], submit: Submit) -> "tuple[StateAudit, Callable[[], Any]]":
    from pathlib import Path

    from src.core.state_audit.store import DB_NAME

    def path_of() -> Any:
        return Path(state_dir()) / DB_NAME

    return StateAudit(StateAuditStore(path_of), submit=submit), path_of
