
from __future__ import annotations

import asyncio
import json
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

import structlog

from src.core import session_change_notice
from src.core.account_switch.auto_restart import at_rest
from src.config.auto_sleep import AutoSleepConfig
from src.core.attention.registry_record import REG_OK
from src.core import unread_identity
from src.core.auto_sleep import live_work, read_times as read_times_mod, swarm_rule, pane_listeners, store
from src.models.activity_status import RESTING
from src.core.auto_sleep.idle_clock import IdleClock
from src.core.swarm import settings as swarm_settings
from src.core.notifications.sources import frames
from src.core.session_startup_gate import GATE_AWAITING
from src.core.session_status import STATUS_FINISHED_UNREAD, STATUS_UNKNOWN
from src.models.auto_sleep import SleepVerdict
from src.models.websocket import WSMessageType

logger = structlog.get_logger()

PASS_SECONDS = 30.0

AGENT_FAMILIES = frozenset({"claude", "codex"})


def is_sleepable_agent(info: Any) -> bool:
    from src.core.agy.identity import info_is_agy

    return info.agent_family in AGENT_FAMILIES or info_is_agy(info)

MAX_SLEEPS_PER_PASS = 3

BOOT_GRACE_SECONDS = 600.0


def leased_member_rows(db_path: Path) -> Set[int]:
    from src.core.db import connect
    from src.core.layouts.lease import LEASES, SESSION_LEASES
    from src.core.layouts.store import member_row_ids_of

    active, held = LEASES.active(), SESSION_LEASES.active()
    if not (active or held) or not db_path.exists():
        return set()
    with closing(connect(db_path, create=False)) as conn:
        rows = member_row_ids_of(conn, active)
        if held:
            marks = ",".join("?" for _ in held)
            rows |= {int(r[0]) for r in conn.execute(
                f"SELECT id FROM sessions WHERE session_uuid IN ({marks})", tuple(held))}
        return rows


def viewer_count(manager: Any, session_id: str) -> int:
    return len(manager._registry.subscribers.get(session_id) or [])


def _read_row(db_path: Path, row_id: int) -> Optional[Dict[str, Any]]:
    from src.core.db import connect

    if not db_path.exists():
        return None
    with closing(connect(db_path, create=False)) as conn:
        found = conn.execute("SELECT * FROM sessions WHERE id = ?", (int(row_id),)).fetchone()
    return dict(found) if found is not None else None


def _default_config_path() -> Path:
    from src.config import settings

    return Path(settings.auth_config_file).expanduser()


def _default_db_path() -> Path:
    from src.config import settings
    from src.core.db import db_path_for

    return db_path_for(settings.get_state_dir())


class Eligible(NamedTuple):

    session_uuid: str
    swarm_member: Optional[swarm_rule.Member]


def parked_at_startup(info: Any) -> bool:
    return info.activity_status == STATUS_UNKNOWN and info.startup_gate == GATE_AWAITING


def _agent_pid(observation: Any) -> Optional[int]:
    record = getattr(getattr(observation, "evidence", None), "registry", None)
    return record.pid if record is not None and record.verdict == REG_OK else None


def _agy_pid_in_table(pane_pid: int, table: Any) -> Optional[int]:
    from src.core.attention.agy_conversation import agy_pid_under

    rows = getattr(table, "rows", None) or {}
    parents = {pid: proc.ppid for pid, proc in rows.items()}
    commands = {pid: proc.command for pid, proc in rows.items()}
    return agy_pid_under(pane_pid, parents, commands)


class AutoSleeper:

    def __init__(
        self,
        app_state: Any,
        clock: IdleClock,
        *,
        sleep: Callable[[str], Awaitable[Any]],
        config_path: Optional[Callable[[], Path]] = None,
        db_path: Optional[Callable[[], Path]] = None,
        now: Optional[Callable[[], datetime]] = None,
        pass_seconds: float = PASS_SECONDS,
        listeners: Optional[Callable[[], pane_listeners.ListenerSnapshot]] = None,
        boot_grace_seconds: float = BOOT_GRACE_SECONDS,
    ) -> None:
        self._app_state = app_state
        self._clock = clock
        self._sleep = sleep
        self._config_path = config_path or _default_config_path
        self._db_path = db_path or _default_db_path
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.pass_seconds = pass_seconds
        self._grace_until = self._now() + timedelta(seconds=boot_grace_seconds)
        self._take_listeners = listeners or pane_listeners.take_snapshot
        self._running = False
        self.holds: Dict[str, Tuple[str, live_work.SleepHold]] = {}
        self.verdicts: Dict[str, Tuple[str, SleepVerdict]] = {}

    def verdict_for(self, session_id: str) -> Optional[SleepVerdict]:
        found = self.verdicts.get(session_id)
        return found[1] if found else None

    def _keep(self, session_id: str, code: str, tmux: Optional[str] = None, **facts: Any) -> None:
        if tmux is None:
            tmux = getattr(self._app_state.session_manager._registry.sessions.get(session_id), "tmux_session", None)
        self.verdicts[session_id] = (tmux or session_id, SleepVerdict(code=code, **facts))

    async def run(self) -> None:
        logger.info("auto_sleep_started", pass_seconds=self.pass_seconds)
        if self.pass_seconds >= 5.0:
            await asyncio.sleep(5.0)
        while True:
            try:
                await self.pass_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "auto_sleep_pass_failed", error=str(exc), error_type=type(exc).__name__
                )
            await self._route_questions()
            await self._card_sweep()
            await asyncio.sleep(self.pass_seconds)

    async def _route_questions(self) -> None:
        from src.core.swarm import alerts, closeout, fact_life, learning, routing, switch

        if not switch.is_on():
            return
        try:
            await routing.sweep(self._app_state)
            await learning.sweep(self._app_state)
            await fact_life.sweep(self._app_state)
            await alerts.sweep(self._app_state)
            await closeout.sweep(self._app_state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("swarm_question_sweep_failed", error=str(exc), error_type=type(exc).__name__)

    async def _card_sweep(self) -> None:
        from src.core.swarm import switch
        from src.core.swarm.cards import sweep

        if not switch.is_on():
            return
        try:
            await sweep.run(self._app_state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("swarm_card_sweep_failed", error=str(exc), error_type=type(exc).__name__)

    def _read_config(self) -> Dict[str, Any]:
        data = json.loads(self._config_path().read_text())
        if not isinstance(data, dict):
            raise ValueError("config.json is not an object")
        return data

    async def pass_once(self) -> List[str]:
        if self._running:
            return []
        self._running = True
        try:
            return await self._pass()
        finally:
            self._running = False

    async def _pass(self) -> List[str]:
        self.verdicts = {}
        self.holds = {}
        manager = getattr(self._app_state, "session_manager", None)
        if manager is None:
            return []
        self._clock.prune(manager._registry.sessions.keys())
        read_times = getattr(getattr(manager, "_unread_store", None), "read_times", None)
        if read_times is not None and getattr(manager, "boot_readopt_finished", True):
            epochs = getattr(manager, "_unread_epochs", {})
            read_times_mod.prune_to_live(read_times, [
                (n, unread_identity.resolve_epoch(epochs, n))
                for n in (getattr(x, "tmux_session", None) for x in manager._registry.sessions.values())])
        try:
            config = await asyncio.to_thread(self._read_config)
        except (OSError, ValueError) as exc:
            logger.warning("auto_sleep_config_unreadable", error=type(exc).__name__)
            return []
        settings = store.read_block(config)
        if not settings.enabled:
            return []
        now = self._now()
        try:
            members = await asyncio.to_thread(swarm_rule.read_members, self._db_path())
        except Exception as exc:  # noqa: BLE001
            logger.warning("auto_sleep_swarm_members_unreadable", error_type=type(exc).__name__)
            return []
        swarm_cfg = swarm_settings.read_block(config)
        swarm_names = {m.tmux_name for m in members.by_row.values()}
        if swarm_names:
            await self._park_startup_bodies(manager, swarm_names, now)
        swarm_names -= {m.tmux_name for m in members.by_row.values() if swarm_rule.is_lead(m.session_uuid, members)}
        due = [
            sid for sid in self._clock.idle_ids()
            if self._idle_long_enough(sid, now, settings, self._clock.is_unread(sid))
            or (swarm_names and self._swarm_due(manager, sid, now, swarm_cfg, swarm_names))
        ]
        due_ids = set(due)
        for sid in list(manager._registry.sessions):
            if sid not in due_ids:
                self._waiting_verdict(manager, sid, now, settings, swarm_cfg, swarm_names)
        if not due:
            return []
        if due and now < self._grace_until:
            for sid in due:
                unread = self._clock.is_unread(sid)
                self._keep(sid, "idle_waiting", idle_since=self._clock.idle_since(sid, unread=unread), detail="boot_grace",
                           threshold_minutes=settings.unread_idle_minutes if unread else settings.idle_minutes)
            return []
        keep_awake = set(settings.keep_awake)
        slept: List[str] = []
        snapshot = pane_listeners.PassSnapshot(self._take_listeners)
        for session_id in due:
            if len(slept) >= MAX_SLEEPS_PER_PASS:
                break
            chosen = await self._eligible(
                manager, session_id, keep_awake, snapshot, settings=settings, members=members,
                swarm_cfg=swarm_cfg
            )
            if chosen is None:
                continue
            outcome = await self._act(session_id, chosen.session_uuid, settings.idle_minutes, chosen.swarm_member)
            if outcome:
                slept.append(chosen.session_uuid)
        return slept

    async def _park_startup_bodies(self, manager: Any, swarm_names: Set[str], now: datetime) -> None:
        watcher = getattr(manager, "_attention_watcher", None)
        if watcher is None:
            return
        for sid, row in list(manager._registry.sessions.items()):
            if getattr(row, "tmux_session", None) not in swarm_names:
                continue
            observation = watcher.observation_for(sid, now=now)
            if observation is None or observation.stale or observation.verdict.state != STATUS_UNKNOWN:
                continue
            info = await manager.get_session_info(sid)
            if info is not None and parked_at_startup(info):
                self._clock.park(sid, now)
            else:
                self._clock.unpark(sid)

    def _waiting_verdict(
        self, manager: Any, session_id: str, now: datetime, settings: AutoSleepConfig, swarm_cfg: Any, swarm_names: Set[str],
    ) -> None:
        if self._clock.run_for(session_id) is None:
            return self._keep(session_id, "not_idle")
        tmux = getattr(manager._registry.sessions.get(session_id), "tmux_session", None)
        if tmux in swarm_names and swarm_cfg is not None:
            return self._keep(session_id, "idle_waiting", tmux, idle_since=self._clock.idle_since(session_id, unread=False),
                              threshold_minutes=swarm_cfg.auto_sleep_idle_minutes)
        unread = self._clock.is_unread(session_id)
        if unread and settings.unread_blocks_sleep:
            return self._keep(session_id, "unread", tmux)
        minutes = settings.unread_idle_minutes if unread else settings.idle_minutes
        return self._keep(session_id, "idle_waiting", tmux, idle_since=self._clock.idle_since(session_id, unread=unread),
                          threshold_minutes=minutes)

    def _swarm_due(self, manager: Any, session_id: str, now: datetime, swarm_cfg: Any, swarm_names: Set[str]) -> bool:
        tmux = getattr(manager._registry.sessions.get(session_id), "tmux_session", None)
        seconds = self._clock.sleep_seconds(session_id, now, unread=False)
        return tmux in swarm_names and seconds is not None and seconds >= swarm_cfg.auto_sleep_idle_minutes * 60

    def _idle_long_enough(
        self, session_id: str, now: datetime, settings: AutoSleepConfig, unread: bool
    ) -> bool:
        if unread and settings.unread_blocks_sleep:
            return False
        minutes = settings.unread_idle_minutes if unread else settings.idle_minutes
        seconds = self._clock.sleep_seconds(session_id, now, unread=unread)
        return seconds is not None and seconds >= minutes * 60

    async def _eligible(
        self, manager: Any, session_id: str, keep_awake: Set[str],
        snapshot: pane_listeners.PassSnapshot,
        *, settings: AutoSleepConfig, members: Optional[swarm_rule.Members] = None, swarm_cfg: Any = None,
    ) -> Optional[Eligible]:
        from src.core import session_sleep

        info = await manager.get_session_info(session_id)
        if info is None or info.session is None or not info.tmux_session:
            return None
        tmux = info.tmux_session
        swarm = members.by_row.get(info.session_row_id) if members is not None else None
        if not is_sleepable_agent(info):
            return self._keep(session_id, "not_agent", tmux)
        watcher = getattr(manager, "_attention_watcher", None)
        observation = watcher.observation_for(session_id, now=self._now()) if watcher else None
        if observation is None or observation.stale:
            return self._keep(session_id, "status_unmeasured", tmux)
        unread = bool(info.unread)
        if info.activity_hint is not None:
            return self._keep(session_id, "shell_running", tmux)
        if swarm is not None:
            if info.activity_status not in RESTING and not parked_at_startup(info):
                return self._keep(session_id, "not_idle", tmux)
            idle_for = self._clock.sleep_seconds(session_id, self._now(), unread=False)
            minutes = (settings.idle_minutes if swarm_rule.is_lead(swarm.session_uuid, members)
                       else getattr(swarm_cfg, "auto_sleep_idle_minutes", None))
            if minutes is None or idle_for is None or idle_for < minutes * 60:
                return self._keep(session_id, "idle_waiting", tmux, idle_since=self._clock.idle_since(session_id, unread=False),
                                  threshold_minutes=minutes)
        elif unread:
            if settings.unread_blocks_sleep:
                return self._keep(session_id, "unread", tmux)
            if info.activity_status != STATUS_FINISHED_UNREAD:
                return self._keep(session_id, "not_idle", tmux)
        elif not at_rest(info):
            return self._keep(session_id, "not_idle", tmux)
        if swarm is None and not self._idle_long_enough(session_id, self._now(), settings, unread):
            return self._keep(session_id, "idle_waiting", tmux, idle_since=self._clock.idle_since(session_id, unread=unread),
                              threshold_minutes=settings.unread_idle_minutes if unread else settings.idle_minutes)
        since = self._clock.idle_since(session_id, unread=False if swarm is not None else unread)
        if swarm is None:
            minutes = settings.idle_minutes
        if info.session_row_id is None:
            return self._keep(session_id, "no_record", tmux)
        try:
            row = await asyncio.to_thread(_read_row, self._db_path(), info.session_row_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("auto_sleep_row_unreadable", session_id=session_id,
                           error_type=type(exc).__name__)
            return self._keep(session_id, "no_record", tmux, detail=type(exc).__name__)
        if row is None or not row.get("session_uuid") or row.get("tmux_name") != info.tmux_session:
            return self._keep(session_id, "no_record", tmux)
        uuid = str(row["session_uuid"])
        if uuid in keep_awake:
            return self._keep(session_id, "keep_awake_list", tmux)
        if not settings.leads_sleep and members is not None and swarm_rule.is_lead(uuid, members):
            return self._keep(session_id, "project_lead", tmux)
        if swarm is None:
            refusal = session_sleep.sleep_refusal(row)
            if refusal is not None:
                return self._keep(session_id, "no_conversation" if refusal.code == session_sleep.REFUSED_NO_CONVERSATION
                                  else "cannot_sleep", tmux, detail=refusal.detail)
        if swarm is not None:
            why = swarm_rule.pending_reason(swarm, members)
            if why is not None:
                logger.info("auto_sleep_swarm_pending", session_id=session_id, agent_id=swarm.agent_id, why=why)
                return self._keep(session_id, "swarm_pending", tmux, detail=str(why))
        parked = parked_at_startup(info)
        if not parked and self._hold(session_id, info, getattr(observation, "evidence", None), require_measured=False):
            return None
        from src.core.agy.identity import info_is_agy

        if await self._serves(manager, session_id, snapshot, _agent_pid(observation), is_agy=info_is_agy(info)):
            return None
        if not parked and await self._fresh_hold(manager, session_id, info):
            return None
        self._keep(session_id, "due", tmux, idle_since=since, threshold_minutes=minutes)
        return Eligible(uuid, swarm)

    def _hold(self, session_id: str, info: Any, evidence: Any, *, require_measured: bool) -> bool:
        hold = live_work.hold_for(evidence, require_measured=require_measured)
        if hold is None:
            return False
        self.holds[session_id] = (info.tmux_session, hold)
        only_unmeasured = tuple(hold.reasons) == (live_work.REASON_UNMEASURED,)
        self._keep(session_id, "work_unmeasured" if only_unmeasured else "work_running", info.tmux_session,
                   reasons=[r for r in hold.reasons if r != live_work.REASON_UNMEASURED])
        logger.info("auto_sleep_kept_awake_live_work", session_id=session_id,
                    reasons=list(hold.reasons), timers_live=hold.timers_live,
                    subagents_running=hold.subagents_running,
                    background_count=hold.background_count, fresh=require_measured)
        return True

    async def _fresh_hold(self, manager: Any, session_id: str, info: Any) -> bool:
        read = getattr(manager, "_fresh_evidence", None)
        if read is None:
            reason, evidence = "no fresh reader wired", None
        else:
            try:
                evidence, reason = await read(session_id), "session not readable"
            except Exception as exc:  # noqa: BLE001
                evidence, reason = None, type(exc).__name__
        if evidence is None:
            logger.warning("auto_sleep_fresh_check_unreadable", session_id=session_id, reason=reason)
            self.holds[session_id] = (info.tmux_session, live_work.SleepHold(
                reasons=(live_work.REASON_UNMEASURED,),
                text="kept awake: could not re-check its timers and background work"))
            self._keep(session_id, "work_unmeasured", info.tmux_session, detail=reason)
            return True
        return self._hold(session_id, info, evidence, require_measured=True)

    async def _serves(
        self, manager: Any, session_id: str, snapshot: pane_listeners.PassSnapshot,
        agent_pid: Optional[int] = None, *, is_agy: bool = False,
    ) -> bool:
        backend = manager._registry.backends.get(session_id)
        pane_pid = None
        if backend is not None:
            pane_pid = await asyncio.to_thread(lambda: getattr(backend, "pid", None))
        if pane_pid is None:
            logger.warning("auto_sleep_listeners_unmeasurable", session_id=session_id,
                           reason="pane pid unknown")
            self._keep(session_id, "ports_unmeasured", detail="pane pid unknown")
            return True
        try:
            taken = await snapshot.get()
            exempt_pid = agent_pid
            if exempt_pid is None and is_agy:
                exempt_pid = _agy_pid_in_table(int(pane_pid), taken.table)
            found = await asyncio.to_thread(taken.pane_listeners, int(pane_pid), exempt_pid)
        except pane_listeners.MeasureError as exc:
            logger.warning("auto_sleep_listeners_unmeasurable", session_id=session_id,
                           reason=str(exc))
            self._keep(session_id, "ports_unmeasured", detail=str(exc))
            return True
        if found:
            self._keep(session_id, "listening", detail=taken.holder_label(found[0]))
            logger.debug("auto_sleep_kept_awake_listener", session_id=session_id,
                         pids=found[:5])
            return True
        return False

    async def _act(self, session_id: str, session_uuid: str, idle_minutes: int,
                   swarm_member: Optional[swarm_rule.Member] = None) -> bool:
        manager = self._app_state.session_manager
        info = await manager.get_session_info(session_id)
        name = (info.label or info.tmux_session) if info is not None else None
        try:
            result = (await swarm_rule.sleep_agent(self._app_state, swarm_member.agent_id) if swarm_member is not None
                      else await self._sleep(session_uuid))
        except Exception as exc:  # noqa: BLE001
            logger.warning("auto_sleep_failed", session_uuid=session_uuid,
                           error_type=type(exc).__name__, error=str(getattr(exc, "detail", exc)))
            return False
        status = getattr(result, "status", None)
        logger.info("auto_sleep_attempted", session_uuid=session_uuid, session_id=session_id,
                    status=status, code=getattr(result, "code", None), idle_minutes=idle_minutes)
        if status != "asleep":
            return False
        self._clock.forget(session_id)
        if swarm_member is not None and swarm_member.is_leader:
            return True
        session_change_notice.publish(self._app_state, {
            "type": WSMessageType.SESSION_AUTO_SLEPT,
            "session_id": session_id,
            "session_uuid": session_uuid,
            "session_name": name or getattr(result, "session_name", None),
            "idle_minutes": idle_minutes,
        })
        frames.auto_slept(session_id, session_uuid, name or getattr(result, "session_name", None), info)
        return True
