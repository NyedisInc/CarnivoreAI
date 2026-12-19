
from __future__ import annotations

import json
import threading
import time
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import structlog

from src.core.timeline import gate
from src.core.timeline.parity_days import DayStore

logger = structlog.get_logger(__name__)

CLASS_AGREE, CLASS_KNOWN, CLASS_REAL = "agree", "known", "real"
CLASS_GAP, CLASS_EMPTY = "timeline_gap", "empty"
FIELD_PRESENT: str = "present"
MAX_DAYS: int = 14
MAX_CONSUMERS: int = 16
MAX_KEYS: int = 32
MAX_SAMPLES: int = 50
MAX_SUBJECTS: int = 256
OTHER: str = "other"
SAMPLE_EVERY_SECONDS: float = 60.0
MAX_SAMPLE_KEYS: int = 10
STORE_NAME: str = "timeline-reader-shadows.json"
STORE_VERSION: int = 1
_COUNTERS: Tuple[str, ...] = ("classes", "known", "gaps", "real_fields", "skips", "excluded")

Answer = Mapping[str, Mapping[str, Any]]


class Diff(NamedTuple):

    key: str
    field: str
    old: Any
    new: Any


@dataclass(frozen=True)
class KnownBugs:

    names: Mapping[str, str] = field(default_factory=dict)
    gaps: Mapping[str, str] = field(default_factory=dict)


Explain = Callable[[Diff], Optional[str]]


class Outcome(NamedTuple):

    klass: str
    diffs: Tuple[Diff, ...]
    explained: Tuple[Tuple[Diff, str], ...]
    gapped: Tuple[Tuple[Diff, str], ...] = ()

    @property
    def unexplained(self) -> Tuple[Diff, ...]:
        named = {d for d, _ in self.explained} | {d for d, _ in self.gapped}
        return tuple(d for d in self.diffs if d not in named)


def diff_answers(old: Answer, new: Answer) -> Tuple[Diff, ...]:
    out: List[Diff] = []
    for key in sorted(set(old) | set(new)):
        if key not in new or key not in old:
            out.append(Diff(key, FIELD_PRESENT, key in old, key in new))
            continue
        out.extend(Diff(key, name, old[key].get(name), new[key].get(name))
                   for name in sorted(set(old[key]) | set(new[key])) if old[key].get(name) != new[key].get(name))
    return tuple(out)


def classify(diffs: Sequence[Diff], known: KnownBugs, explain: Optional[Explain] = None) -> Outcome:
    if not diffs:
        return Outcome(CLASS_AGREE, (), ())
    explained: List[Tuple[Diff, str]] = []
    gapped: List[Tuple[Diff, str]] = []
    for diff in diffs:
        name = explain(diff) if explain is not None else None
        if name is not None and name in known.names:
            explained.append((diff, name))
        elif name is not None and name in known.gaps:
            gapped.append((diff, name))
    if len(explained) + len(gapped) < len(diffs):
        klass = CLASS_REAL
    else:
        klass = CLASS_GAP if gapped else CLASS_KNOWN
    return Outcome(klass, tuple(diffs), tuple(explained), tuple(gapped))


def _bump(counter: Counter, name: str, by: int = 1) -> None:
    counter[name if name in counter or len(counter) < MAX_KEYS else OTHER] += by


@dataclass
class ConsumerDay:

    comparisons: int = 0
    empty: int = 0
    classes: Counter = field(default_factory=Counter)
    known: Counter = field(default_factory=Counter)
    gaps: Counter = field(default_factory=Counter)
    real_fields: Counter = field(default_factory=Counter)
    skips: Counter = field(default_factory=Counter)
    excluded: Counter = field(default_factory=Counter)

    def stored(self) -> Dict[str, Any]:
        return {"comparisons": self.comparisons, "empty": self.empty, **{name: dict(getattr(self, name)) for name in _COUNTERS}}

    @classmethod
    def from_stored(cls, data: Mapping[str, Any]) -> "ConsumerDay":
        day = cls(int(data["comparisons"]), int(data["empty"]))
        for name in _COUNTERS:
            setattr(day, name, Counter({str(k): int(v) for k, v in list((data.get(name) or {}).items())[:MAX_KEYS]}))
        return day


def default_store_path() -> Path:
    from src.config import settings  # noqa: PLC0415

    from src.core.pipeline.contract import PLUGIN_DIR  # noqa: PLC0415

    return Path(settings.get_state_dir()) / PLUGIN_DIR / STORE_NAME


class ReaderShadows:

    def __init__(self, *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 enabled: Callable[[], bool] = gate.hook_on, monotonic: Callable[[], float] = time.monotonic,
                 store_path: Callable[[], Optional[Path]] = default_store_path, every: float = SAMPLE_EVERY_SECONDS) -> None:
        self._clock, self._enabled, self._monotonic, self._every = clock, enabled, monotonic, every
        self._path_of, self._store = store_path, DayStore(store_path)
        self._lock = threading.Lock()
        self._days: "OrderedDict[str, Dict[str, ConsumerDay]]" = OrderedDict()
        self._loaded = False
        self._samples: Deque[Dict[str, Any]] = deque(maxlen=MAX_SAMPLES)
        self._seen: "OrderedDict[Tuple[str, str], float]" = OrderedDict()
        self._last_real: "OrderedDict[Tuple[str, str], Tuple[Tuple[str, str], ...]]" = OrderedDict()

    def enabled(self) -> bool:
        try:
            return bool(self._enabled())
        except (OSError, ValueError, ImportError) as exc:
            logger.warning("timeline_reader_shadow_gate_failed", error=type(exc).__name__)
            return False

    def due(self, consumer: str, subject: str) -> bool:
        if not self.enabled():
            return False
        now, key = self._monotonic(), (consumer, subject)
        with self._lock:
            last = self._seen.get(key)
            if last is not None and now - last < self._every:
                return False
            self._seen[key] = now
            self._seen.move_to_end(key)
            while len(self._seen) > MAX_SUBJECTS:
                self._seen.popitem(last=False)
        return True

    def skip(self, consumer: str, reason: str) -> None:
        with self._lock:
            _bump(self._tally(consumer).skips, reason)
            text = self._due_text()
        if text is not None:
            self._store.write(text)

    def exclude(self, consumer: str, reason: str, count: int = 1) -> None:
        if count <= 0:
            return
        with self._lock:
            _bump(self._tally(consumer).excluded, reason, count)
            text = self._due_text()
        if text is not None:
            self._store.write(text)

    def observe(self, consumer: str, subject: str, old: Answer, new: Answer, known: KnownBugs,
                explain: Optional[Explain] = None) -> Optional[Outcome]:
        try:
            if not self.enabled():
                return None
            outcome = classify(diff_answers(old, new), known, explain)
            self._file(consumer, subject, outcome, bool(old or new))
            return outcome
        except (TypeError, AttributeError, KeyError, ValueError, IndexError) as exc:
            logger.error("timeline_reader_shadow_bug", consumer=consumer, error=type(exc).__name__, exc_info=True)
            return None

    def _tally(self, consumer: str) -> ConsumerDay:
        self._ensure_loaded()
        day = self._clock().date().isoformat()
        consumers = self._days.setdefault(day, {})
        for stale in sorted(self._days)[:-MAX_DAYS]:
            del self._days[stale]
        if consumer not in consumers and len(consumers) >= MAX_CONSUMERS:
            consumer = OTHER
        return consumers.setdefault(consumer, ConsumerDay())

    def _file(self, consumer: str, subject: str, outcome: Outcome, nonempty: bool) -> None:
        with self._lock:
            tally = self._tally(consumer)
            tally.comparisons += nonempty
            tally.empty += not nonempty
            tally.classes[outcome.klass if nonempty else CLASS_EMPTY] += 1
            for _diff, name in outcome.explained:
                _bump(tally.known, name)
            for _diff, name in outcome.gapped:
                _bump(tally.gaps, name)
            if outcome.klass == CLASS_REAL:
                for diff in outcome.unexplained:
                    _bump(tally.real_fields, diff.field)
            if outcome.klass == CLASS_AGREE:
                self._last_real.pop((consumer, subject), None)
            elif outcome.klass == CLASS_REAL:
                self._note_real(consumer, subject, outcome)
            text = self._due_text()
        if text is not None:
            self._store.write(text)

    def _note_real(self, consumer: str, subject: str, outcome: Outcome) -> None:
        unexplained = list(outcome.unexplained)
        signature = tuple((d.key, d.field) for d in unexplained)
        self._samples.append({"at": self._clock().isoformat(), "consumer": consumer, "subject": subject,
                              "keys": [d.key for d in unexplained[:MAX_SAMPLE_KEYS]],
                              "fields": sorted({d.field for d in unexplained}), "count": len(unexplained)})
        key = (consumer, subject)
        if self._last_real.get(key) == signature:
            self._last_real.move_to_end(key)
            return
        self._last_real[key] = signature
        self._last_real.move_to_end(key)
        while len(self._last_real) > MAX_SUBJECTS:
            self._last_real.popitem(last=False)
        logger.warning("timeline_reader_shadow_real", consumer=consumer, subject=subject,
                       keys=[d.key for d in unexplained[:MAX_SAMPLE_KEYS]], fields=sorted({d.field for d in unexplained}),
                       count=len(unexplained))

    def _due_text(self) -> Optional[str]:
        now = self._monotonic()
        if not self._store.due(now):
            return None
        stored = {day: {name: tally.stored() for name, tally in consumers.items()} for day, consumers in self._days.items()}
        text = _dumps(stored) if self._path_of() is not None else None
        if text is not None:
            self._store.written_at = now
        return text

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        for day, consumers in _load(self._path_of()).items():
            self._days.setdefault(day, consumers)

    def snapshot(self) -> Dict[str, Any]:
        enabled = self.enabled()
        with self._lock:
            self._ensure_loaded()
            days = [{"day": day, "consumers": {name: tally.stored() for name, tally in self._days[day].items()}}
                    for day in sorted(self._days, reverse=True)]
            return {"enabled": enabled, "kept_days": MAX_DAYS, "sample_every_seconds": self._every,
                    "days": days, "samples": list(self._samples)}


def gate_clean(day: Mapping[str, Any]) -> bool:
    classes = day.get("classes") or {}
    return int(day.get("comparisons") or 0) > 0 and not classes.get(CLASS_REAL) and not classes.get(CLASS_GAP)


def _dumps(days: Mapping[str, Mapping[str, Any]]) -> str:
    return json.dumps({"version": STORE_VERSION, "days": days}, sort_keys=True)


def _load(path: Optional[Path]) -> "OrderedDict[str, Dict[str, ConsumerDay]]":
    out: "OrderedDict[str, Dict[str, ConsumerDay]]" = OrderedDict()
    if path is None or not path.exists():
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != STORE_VERSION:
            logger.warning("timeline_reader_shadow_store_version", version=data.get("version"))
            return out
        for day in sorted(data["days"])[-MAX_DAYS:]:
            out[str(day)] = {str(name): ConsumerDay.from_stored(counts) for name, counts in list(data["days"][day].items())[:MAX_CONSUMERS]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("timeline_reader_shadow_store_unreadable", error=type(exc).__name__, detail=str(exc)[:200])
        return OrderedDict()
    return out


SHADOWS = ReaderShadows()
