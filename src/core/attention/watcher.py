
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import structlog

from src.core.attention.evidence import (
    AttentionVerdict,
    Evidence, EvidenceIdentity,
    REASON_NO_EVIDENCE,
    REASON_EVIDENCE_DISAGREES,
    STATE_UNKNOWN,
    TIER_NONE,
    STATE_BUSY,
    STATE_DONE_IDLE,
    STATE_NEEDS_USER,
)
from src.core.attention.ledger import AttentionLedger, Transition
from src.core.attention.diagnostics import ObservationDiagnostic, describe
from src.core.attention.raise_gate import policy_for, resolve_raise
from src.core.attention.registry_index import default_registry_directory
from src.core.attention.resolve import resolve_attention
from src.core.attention.settle_wake import settle_delay
from src.core.attention.restart_floor import RestartFloors
from src.core.attention.startup_quiet import StartupQuiet
from src.core.attention.toast_kind import toast_kind_for
from src.core.attention.wake import WakeSources
from src.core.perf_hooks.monitor import PERF

if TYPE_CHECKING:
    from src.core.attention.light_hold import LightHold

logger = structlog.get_logger()

DEFAULT_TICK_SECONDS: float = 2.0

RESTING_HOLD_SECONDS: float = 4.0
MAX_READ_CONCURRENCY: int = 4
MISSED_CYCLES: int = 3
STALL_BACKSTOP_SECONDS: float = 30.0


@dataclass(frozen=True)
class WatchTarget:

    session_id: str

    key: str

    generation: Optional[tuple] = None


@dataclass(frozen=True)
class Observation:

    verdict: AttentionVerdict

    evidence: Evidence

    new_user_prompt_at: Optional[datetime]

    transcript_appended: bool
    revision: int = 0
    stale: bool = False
    light_verdict: Optional[AttentionVerdict] = None
    light_until: Optional[datetime] = None
    cycle: int = 0

    @property
    def observed_at(self) -> datetime:
        return self.evidence.now

    @property
    def painted(self) -> AttentionVerdict:
        return self.light_verdict if self.light_verdict is not None else self.verdict


class AttentionWatcher:

    _last_pass_kind: str = "full"

    def __init__(
        self,
        *,
        list_targets: Callable[[], Sequence[WatchTarget]],
        read_evidence: Callable[[WatchTarget, datetime], Optional[Evidence]],
        raise_toast: Callable[[WatchTarget, str, Transition], None],
        set_unread: Callable[[WatchTarget], None],
        on_busy_edge: Callable[[WatchTarget, Transition], None],
        ledger: AttentionLedger,
        on_observation: Optional[Callable[[WatchTarget, "Observation"], None]] = None,
        on_done_edge: Optional[Callable[[WatchTarget, Transition], None]] = None,
        on_transition: Optional[Callable[[WatchTarget, Transition], None]] = None,
        read_policy: Optional[Callable[[WatchTarget], Tuple[bool, Any]]] = None,
        now: Optional[Callable[[], datetime]] = None,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        registry_directory: Optional[str] = None,
        watch_paths: Optional[Callable[[Set[str]], Mapping[str, Sequence[str]]]] = None,
        restart_floors: Optional[RestartFloors] = None,
        on_pass_end: Optional[Callable[[], None]] = None,
        hold_verdict: Optional[Callable[[WatchTarget, "Observation"], AttentionVerdict]] = None,
        light_hold: Optional["LightHold"] = None,
    ) -> None:
        self._hold_verdict = hold_verdict
        self._light_hold = light_hold
        self._list_targets = list_targets
        self._read_evidence = read_evidence
        self._raise_toast = raise_toast
        self._set_unread = set_unread
        self._on_busy_edge = on_busy_edge
        self._on_observation = on_observation
        self._on_pass_end = on_pass_end
        self._on_done_edge = on_done_edge
        self._on_transition = on_transition
        self._read_policy = read_policy
        self._ledger = ledger
        self._now = now if now is not None else _utc_now
        self.tick_seconds = tick_seconds
        self._registry_directory = (
            registry_directory
            if registry_directory is not None
            else default_registry_directory()
        )
        self._wake = WakeSources(self._registry_directory,
                                 watch_files=watch_paths is not None)
        self._resting_since: Dict[str, datetime] = {}
        self._observations: Dict[str, Observation] = {}
        self._targets: Dict[str, WatchTarget] = {}
        self._identities: Dict[str, tuple] = {}
        self._last_prompt_from_agent: Dict[str, bool] = {}
        self._startup_quiet = StartupQuiet()
        self._restart_floors = restart_floors if restart_floors is not None else RestartFloors()
        self._revision = 0
        self._cycles = 0
        self._last_cycle_at: Optional[datetime] = None
        self._watch_paths = watch_paths


    async def run(self) -> None:
        self._open_watch()
        logger.info(
            "attention_watcher_started",
            tick_seconds=self.tick_seconds,
            registry_directory=self._registry_directory,
            early_wake=self._wake.early_wake,
            file_trigger=self._wake.file_trigger,
        )
        try:
            while True:
                try:
                    started = time.monotonic()
                    acted = await self._next_pass()
                    PERF.record_watcher_pass(time.monotonic() - started, self._last_pass_kind)
                    logger.debug("attention_watcher_tick", transitions=acted)
                    await self._wait_for_work()
                except asyncio.CancelledError:
                    logger.info("attention_watcher_stopping")
                    raise
                except Exception as exc:
                    logger.warning(
                        "attention_watcher_tick_failed",
                        error=str(exc),
                        error_type=type(exc).__name__,
                    )
                    await asyncio.sleep(self.tick_seconds)
        finally:
            self._close_watch()

    async def _next_pass(self) -> int:
        self._last_pass_kind = "full" if self._wake.full_due() else "targeted"
        if self._last_pass_kind == "full":
            acted = await self.tick_once()
            self._wake.full_pass_done(self.tick_seconds)
            self._rearm_trigger()
            return acted
        return await self.tick_sessions(self._wake.take_files())

    async def tick_sessions(self, session_ids: Set[str]) -> int:
        try:
            listed = [t for t in self._list_targets() if t.session_id in session_ids]
        except Exception as exc:
            logger.warning("attention_targets_unreadable", error=str(exc),
                           error_type=type(exc).__name__)
            return 0
        targets = [t for t in listed if self._targets.get(t.session_id) == t]
        if not targets:
            return 0
        acted = await self._read_and_apply(targets, self._now(), complete_cycle=False)
        for target in targets:
            self._settle_wake(target.session_id)
        return acted

    def _settle_wake(self, session_id: str) -> None:
        delay = settle_delay(self._observations.get(session_id))
        if delay is not None:
            self._wake.wake_later(session_id, delay)

    def _rearm_trigger(self) -> None:
        if not self._wake.file_trigger or self._watch_paths is None:
            return
        try:
            by_session = self._watch_paths(set(self._targets))
        except Exception as exc:
            logger.warning("attention_watch_paths_unreadable", error=str(exc),
                           error_type=type(exc).__name__)
            return
        desired: Dict[str, Set[str]] = {}
        for session_id, paths in by_session.items():
            for path in paths:
                desired.setdefault(path, set()).add(session_id)
        self._wake.rearm(desired)

    async def tick_once(self) -> int:
        self._wake.full_pass_started()
        try:
            targets = list(self._list_targets())
        except Exception as exc:
            logger.warning(
                "attention_targets_unreadable",
                error=str(exc),
                error_type=type(exc).__name__,
            )
            self._complete_cycle()
            for target in self._targets.values():
                self._expire(target, self._now())
            self._finish_pass()
            return 0
        live_keys = {target.key for target in targets}
        self._prune_resting(live_keys)
        for key in self._ledger.tracked_keys():
            if key not in live_keys:
                self._ledger.forget(key)
                self._identities.pop(key, None)
                self._last_prompt_from_agent.pop(key, None)
        for key in [k for k in self._last_prompt_from_agent if k not in live_keys]:
            del self._last_prompt_from_agent[key]
        live_ids = {target.session_id for target in targets}
        self._startup_quiet.retain_only(live_ids, self._now())
        self._observations = {
            key: value for key, value in self._observations.items() if key in live_ids
        }
        if self._light_hold is not None:
            self._light_hold.retain(live_keys)
        self._targets = {target.session_id: target for target in targets}
        return await self._read_and_apply(targets, self._now(), complete_cycle=True)

    async def _read_and_apply(
        self, targets: List[WatchTarget], now: datetime, *, complete_cycle: bool
    ) -> int:
        from src.core.perf_hooks import executors  # noqa: PLC0415

        pool = executors.attention_executor()
        if targets:
            prepare = getattr(self._read_evidence, "prepare_pass", None)
            if callable(prepare):
                await executors.run_in(pool, prepare, now, allow_reuse=not complete_cycle)
        workers = min(MAX_READ_CONCURRENCY, len(targets))
        if workers <= 1:
            readings = await executors.run_in(pool, self._read_all, targets, now) if targets else []
        else:
            chunks: List[List[WatchTarget]] = [[] for _ in range(workers)]
            for idx, target in enumerate(targets):
                chunks[idx % workers].append(target)
            chunk_results = await asyncio.gather(*(executors.run_in(pool, self._read_all, chunk, now) for chunk in chunks))
            by_id = {t.session_id: (t, ev) for batch in chunk_results for (t, ev) in batch}
            readings = [by_id[t.session_id] for t in targets]
        if complete_cycle:
            self._complete_cycle()
        try:
            return self._apply_readings(targets, readings, now)
        finally:
            self._finish_pass()

    def _apply_readings(
        self, targets: List[WatchTarget], readings: Sequence[Tuple[WatchTarget, Optional[Evidence]]], now: datetime,
    ) -> int:
        try:
            current = {target.session_id: target for target in self._list_targets()}
        except Exception as exc:
            logger.warning("attention_targets_recheck_failed", error=str(exc),
                           error_type=type(exc).__name__)
            for target in targets:
                self._expire(target, self._now())
            return 0
        acted = 0
        for target, evidence in readings:
            if current.get(target.session_id) != target:
                self._observations.pop(target.session_id, None)
                continue
            if evidence is None:
                self._resting_since.pop(target.key, None)
                self._expire(target, now)
            elif self._apply(target, evidence):
                acted += 1
        return acted

    def observed_session_ids(self) -> List[str]:
        return list(self._observations)

    def begin_startup_quiet(self, session_id: str) -> None:
        self._startup_quiet.arm(session_id, self._now())

    def invalidate_session(self, session_id: str) -> None:
        self.begin_startup_quiet(session_id)
        self._restart_floors.stamp(session_id, self._now())
        self._observations.pop(session_id, None)
        target = self._targets.get(session_id)
        if target is not None:
            self._resting_since.pop(target.key, None)
            self._last_prompt_from_agent.pop(target.key, None)

    def is_peer_turn(self, key: str) -> bool:
        return bool(self._last_prompt_from_agent.get(key, False))

    def process_floor_for(self, session_id: Optional[str]) -> Optional[datetime]:
        return self._restart_floors.floor_for(session_id)

    def abandon_process_floor(self, session_id: str) -> None:
        self._restart_floors.abandon(session_id)

    def _finish_pass(self) -> None:
        if self._on_pass_end is None:
            return
        try:
            self._on_pass_end()
        except Exception as exc:
            logger.warning("attention_pass_end_failed", error=str(exc), error_type=type(exc).__name__)

    def _complete_cycle(self) -> None:
        self._cycles += 1
        self._last_cycle_at = self._now()

    def observation_for(
        self, session_id: str, now: Optional[datetime] = None
    ) -> Optional[Observation]:
        observation = self._observations.get(session_id)
        if observation is not None and observation.light_until is not None and (now or self._now()) >= observation.light_until:
            observation = replace(observation, light_verdict=None, light_until=None, new_user_prompt_at=None, transcript_appended=False)
        if observation is None or observation.stale:
            return observation
        missed = self._cycles - observation.cycle
        anchor = self._last_cycle_at or observation.observed_at
        since_cycle = ((now or self._now()) - anchor).total_seconds()
        stalled = since_cycle >= max(STALL_BACKSTOP_SECONDS, MISSED_CYCLES * self.tick_seconds)
        if missed < MISSED_CYCLES and not stalled:
            return observation
        return replace(
            observation,
            verdict=AttentionVerdict(
                STATE_UNKNOWN, REASON_NO_EVIDENCE, TIER_NONE,
                detail=("three observation cycles completed without fresh evidence"
                        if missed >= MISSED_CYCLES
                        else "no observation cycle completed within the stall backstop"),
            ),
            evidence=replace(observation.evidence, dialog=None, startup_screen=None),
            stale=True, new_user_prompt_at=None, transcript_appended=False, light_verdict=None, light_until=None,
        )

    def diagnostics(self, now: Optional[datetime] = None) -> List[ObservationDiagnostic]:
        instant = now or self._now()
        observed = ((sid, self.observation_for(sid, instant)) for sid in self._observations)
        return [describe(sid, obs, instant, STATE_UNKNOWN) for sid, obs in observed if obs is not None]

    def _expire(self, target: WatchTarget, now: datetime) -> None:
        previous = self._observations.get(target.session_id)
        observation = self.observation_for(target.session_id, now)
        released = previous is not None and previous.light_verdict is not None and observation is not None and observation.light_verdict is None
        if observation is None or not (observation.stale or released) or observation is previous:
            return
        self._revision += 1
        observation = replace(observation, revision=self._revision)
        self._observations[target.session_id] = observation
        if self._light_hold is not None:
            self._light_hold.forget(target.key)
        if self._on_observation is not None:
            self._call("attention_observation_failed", target,
                       self._on_observation, target, observation)

    def _prune_resting(self, live_keys: Set[str]) -> None:
        for key in [k for k in self._resting_since if k not in live_keys]:
            del self._resting_since[key]

    def _resting_held(self, target: WatchTarget, evidence: Evidence) -> bool:
        pane = evidence.active_pane()
        if pane is None or pane.resting_prompt is not True:
            self._resting_since.pop(target.key, None)
            return False
        first = self._resting_since.get(target.key)
        if first is None:
            self._resting_since[target.key] = evidence.now
            return False
        try:
            held = (evidence.now - first).total_seconds()
        except TypeError:
            return False
        return held >= RESTING_HOLD_SECONDS

    def _read_all(
        self, targets: Sequence[WatchTarget], now: datetime
    ) -> List[Tuple[WatchTarget, Optional[Evidence]]]:
        readings: List[Tuple[WatchTarget, Optional[Evidence]]] = []
        for target in targets:
            try:
                readings.append((target, self._read_evidence(target, now)))
            except Exception as exc:
                logger.warning(
                    "attention_evidence_unreadable",
                    key=target.key,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                readings.append((target, None))
        return readings


    def _apply(self, target: WatchTarget, evidence: Evidence) -> bool:
        identity = evidence.identity
        if identity is not None:
            previous = self._identities.get(target.key)
            if previous is not None:
                changed = len(previous) != len(identity) or any(
                    old is not None and new is not None and old != new
                    for old, new in zip(previous, identity)
                )
                if changed:
                    self._ledger.forget(target.key)
                    self._resting_since.pop(target.key, None)
                    self._last_prompt_from_agent.pop(target.key, None)
                else:
                    merged = tuple(new if new is not None else old for old, new in zip(previous, identity))
                    identity = EvidenceIdentity._make(merged) if len(merged) == 5 else merged
                    evidence = replace(evidence, identity=identity)
            self._identities[target.key] = identity
        evidence = replace(
            evidence, resting_prompt_held=self._resting_held(target, evidence)
        )
        verdict = resolve_attention(evidence)
        clear = evidence.dialog_clear()
        if (self._ledger.confirmed_state(target.key) == STATE_NEEDS_USER
                and verdict.state in (STATE_BUSY, STATE_DONE_IDLE) and not clear):
            verdict = AttentionVerdict(
                STATE_UNKNOWN, REASON_EVIDENCE_DISAGREES, TIER_NONE,
                detail="screen did not confirm that the outstanding dialog closed",
            )
        prompt_from_agent = evidence.last_prompt_from_agent
        if prompt_from_agent is not None:
            self._last_prompt_from_agent[target.key] = prompt_from_agent
        prompt_at = getattr(evidence.active_transcript(), "newest_user_prompt_at", None)
        append_at = evidence.append_at()
        new_prompt_at, appended = self._ledger.note_transcript(
            target.key, user_prompt_at=prompt_at, append_at=append_at,
        )
        self._revision += 1
        observation = Observation(verdict, evidence, new_prompt_at, appended,
                                  self._revision, cycle=self._cycles)
        if self._hold_verdict is not None and (held := self._hold_verdict(target, observation)) is not verdict:
            verdict, observation = held, replace(observation, verdict=held)
        if self._light_hold is not None and (bridged := self._light_hold.hold(target, observation)) is not None:
            observation = replace(observation, light_verdict=bridged.verdict,
                                  light_until=evidence.now + timedelta(seconds=bridged.left))
        self._observations[target.session_id] = observation
        if observation.light_until is not None:
            self._settle_wake(target.session_id)
        if new_prompt_at is not None:
            self._startup_quiet.end(target.session_id)
        transition = self._ledger.observe(
            target.key, verdict, evidence.now, last_append_at=append_at,
        )
        if (transition is not None and transition.state == STATE_DONE_IDLE
                and self._startup_quiet.swallows_done(target.session_id, evidence.now)):
            logger.info("attention_startup_turn_quiet", session_id=target.session_id,
                        key=target.key)
            transition = None
        if transition is not None:
            if self._on_transition is not None:
                self._call("attention_transition_hook_failed", target, self._on_transition, target, transition)
            self._act(target, transition)
        if self._on_observation is not None:
            self._call("attention_observation_failed", target,
                       self._on_observation, target, observation)
        return transition is not None

    def _act(self, target: WatchTarget, transition: Transition) -> None:
        if transition.state == STATE_BUSY:
            self._call(
                "attention_busy_edge_failed",
                target,
                self._on_busy_edge,
                target,
                transition,
            )
            return
        attached, policy = policy_for(self._read_policy, target)
        if transition.state == STATE_DONE_IDLE:
            peer_turn = self.is_peer_turn(target.key)
            if not bool(getattr(policy, "agent_managed", False)) and not peer_turn:
                self._call(
                    "attention_set_unread_failed", target, self._set_unread, target
                )
            elif peer_turn:
                logger.info(
                    "attention_peer_turn_quiet",
                    session_id=target.session_id,
                    key=target.key,
                )
            if self._on_done_edge is not None:
                self._call("attention_done_edge_failed", target,
                           self._on_done_edge, target, transition)
        kind = toast_kind_for(transition)
        if kind is None:
            return
        gate = resolve_raise(kind, policy_store_attached=attached, policy=policy, needs_you=True)
        if not gate.raises_toast:
            logger.info(
                gate.log_event or "attention_toast_suppressed",
                session_id=target.session_id,
                key=target.key,
                **gate.log_fields,
            )
            return
        logger.info(
            "attention_transition",
            session_id=target.session_id,
            key=target.key,
            state=transition.state,
            reason=transition.reason,
            previous_state=transition.previous_state,
            tier=transition.verdict.tier,
            toast_kind=kind,
        )
        self._call(
            "attention_raise_toast_failed",
            target,
            self._raise_toast,
            target,
            kind,
            transition,
        )

    def _call(
        self, event: str, target: WatchTarget, action: Callable, *args: Any
    ) -> None:
        try:
            action(*args)
        except Exception as exc:
            logger.warning(
                event,
                session_id=target.session_id,
                key=target.key,
                error=str(exc),
                error_type=type(exc).__name__,
            )


    def poke(self, key: str) -> None:
        self._wake.poke(key)

    @property
    def _waiter(self):
        return self._wake.waiter

    def _open_watch(self) -> None:
        self._wake.open()

    def _close_watch(self) -> None:
        self._wake.close()

    async def _wait_for_work(self) -> str:
        return await self._wake.wait(self.tick_seconds)

    async def _backstop(self, timeout: Optional[float] = None) -> bool:
        return await self._wake.backstop(self.tick_seconds if timeout is None else timeout)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
