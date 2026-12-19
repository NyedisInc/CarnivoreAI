
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Optional, Sequence, Tuple, Union

import structlog

from src.core.attention.evidence import FAMILY_CODEX, STATE_BUSY
from src.core.attention.registry_record import REG_BUSY
from src.core.background_work.measured import ProcessSnapshot
from src.core.stuck import constants as C
from src.core.stuck.detectors import evaluate, measured_kinds, order_items
from src.core.stuck.facts import StalledFact, StuckInputs
from src.core.stuck.model import StuckItem
from src.core.stuck.pane_gate import pane_may_be_judged
from src.core.stuck.pane_watch import PaneWatch
from src.core.stuck.process_facts import DEFAULT_IO, ProcessIO, SlowFacts, read_slow_facts

logger = structlog.get_logger(__name__)

MAX_SESSIONS = 512


@dataclass
class _Held:

    key: Tuple[Any, ...]
    taken_at: float
    facts: SlowFacts


class StuckMonitor:

    def __init__(self, *, allow_source: Callable[[], Sequence[str]] = lambda: (), io: ProcessIO = DEFAULT_IO,
                 clock: Callable[[], float] = time.monotonic,
                 is_server: Optional[Callable[[int, str, Sequence[int]], Optional[bool]]] = None) -> None:
        if is_server is not None:
            io = replace(io, is_server=is_server)
        self.pane = PaneWatch()
        self._allow, self._io, self._clock = allow_source, io, clock
        self._lock = threading.Lock()
        self._held: Dict[str, _Held] = {}
        self._first_seen: Dict[Tuple[str, str], datetime] = {}
        self._last: Dict[str, Dict[str, Tuple[StuckItem, float]]] = {}

    def retain(self, session_ids: Sequence[str]) -> None:
        keep = set(session_ids)
        self.pane.retain(keep)
        with self._lock:
            self._held = {k: v for k, v in self._held.items() if k in keep}
            self._first_seen = {k: v for k, v in self._first_seen.items() if k[0] in keep}
            self._last = {k: v for k, v in self._last.items() if k in keep}

    def evaluate(self, session_id: str, evidence: Any, *, transcript_path: Optional[Path], rollout_path: Optional[str],
                 snapshot: Union[ProcessSnapshot, Callable[[], ProcessSnapshot], None], now: datetime,
                 ) -> Optional[Tuple[StuckItem, ...]]:
        registry = evidence.registry
        if evidence.agent_family == FAMILY_CODEX:
            inputs = self._codex_inputs(session_id, evidence, rollout_path, now)
        elif registry is not None and registry.known:
            self.pane.note_busy(session_id, registry.status == REG_BUSY)
            inputs = self._claude_inputs(session_id, evidence, transcript_path, snapshot, now)
        else:
            return None
        found = [self._stamp(session_id, item, now) for item in evaluate(inputs)]
        return self._with_carry_over(session_id, found, measured_kinds(inputs))

    def _with_carry_over(self, session_id: str, found: Sequence[StuckItem], measured: FrozenSet[str]
                         ) -> Optional[Tuple[StuckItem, ...]]:
        at = self._clock()
        with self._lock:
            kept = {item.ident: (item, at) for item in found}
            for ident, (item, taken) in self._last.get(session_id, {}).items():
                if item.kind not in measured and at - taken < C.CARRY_OVER_SECONDS:
                    kept.setdefault(ident, (item, taken))
            self._last[session_id] = kept
        if kept:
            return tuple(order_items(item for item, _taken in kept.values()))
        return () if measured - {C.KIND_STALLED_AGENT} else None

    def _claude_inputs(self, session_id: str, evidence: Any, transcript_path: Optional[Path],
                       snapshot: Union[ProcessSnapshot, Callable[[], ProcessSnapshot], None], now: datetime) -> StuckInputs:
        registry = evidence.registry
        started = _process_started(evidence)
        slow = self._slow(session_id, registry.pid if started is not None else None, snapshot, transcript_path, started, now)
        facts = getattr(evidence, "transcript", None)
        open_tool = getattr(facts, "open_tool_call", None)
        tally = getattr(evidence, "subagents", None)
        stalled = tuple(StalledFact(a.agent_id, a.description, a.last_activity_at)
                        for a in getattr(tally, "long_stalled", ()) or ())
        return StuckInputs(
            now=now, shells=slow.shells, owner_state=slow.owner_state, parked=slow.parked, exempt_agents=slow.exempt_agents,
            session_monitor=slow.session_monitor, registry_busy=registry.status == REG_BUSY,
            pane_unchanged_since=self.pane.unchanged_since(session_id) if pane_may_be_judged(evidence) else None,
            pane_digest=self.pane.unchanged_digest(session_id) if pane_may_be_judged(evidence) else None,
            open_tool=(open_tool[0], open_tool[1]) if open_tool and open_tool[1] else None,
            stalled=stalled, leftover_tasks=getattr(evidence, "background_leftovers", None), allow=tuple(self._allow()))

    def _codex_inputs(self, session_id: str, evidence: Any, rollout_path: Optional[str], now: datetime) -> StuckInputs:
        from src.core.attention.resolve import resolve_attention

        busy = resolve_attention(evidence).state == STATE_BUSY
        self.pane.note_busy(session_id, busy)
        written = self._io.mtime_of(rollout_path) if rollout_path else None
        return StuckInputs(now=now, codex_busy=busy, codex_output_at=written, codex_rollout=rollout_path,
                           pane_unchanged_since=self.pane.unchanged_since(session_id),
                           pane_digest=self.pane.unchanged_digest(session_id), allow=tuple(self._allow()))

    def _slow(self, session_id: str, claude_pid: Optional[int],
              snapshot: Union[ProcessSnapshot, Callable[[], ProcessSnapshot], None],
              transcript_path: Optional[Path], started: Optional[datetime], now: datetime) -> SlowFacts:
        key = (claude_pid, started, str(transcript_path))
        at = self._clock()
        with self._lock:
            held = self._held.get(session_id)
        if held is not None and held.key == key and at - held.taken_at < C.PROCESS_READ_INTERVAL_SECONDS:
            return held.facts
        table = snapshot() if callable(snapshot) else snapshot
        facts = read_slow_facts(claude_pid=claude_pid, snapshot=table, transcript_path=transcript_path,
                                process_started_at=started, now=now, io=self._io)
        with self._lock:
            self._held[session_id] = _Held(key, at, facts)
            while len(self._held) > MAX_SESSIONS:
                self._held.pop(next(iter(self._held)))
        return facts

    def _stamp(self, session_id: str, item: StuckItem, now: datetime) -> StuckItem:
        if item.since is not None:
            return item
        with self._lock:
            first = self._first_seen.setdefault((session_id, item.ident), now)
        return replace(item, since=first)


def _process_started(evidence: Any) -> Optional[datetime]:
    from src.core.subagents.tally import process_start_for

    return process_start_for(evidence.registry, evidence.identity.conversation_uuid)
