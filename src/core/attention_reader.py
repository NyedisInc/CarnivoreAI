
from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set, Tuple

import structlog

from src.core.agent_family_display import resolve_family_for_display
from src.core.attention.shell_only import FAMILY_SHELL, ShellSettle, pane_runs_only_shell, panes_run_no_agent
from src.core.attention.agent_prompt import (
    last_prompt_from_agent_agy,
    last_prompt_from_agent_claude,
    last_prompt_from_agent_codex,
)
from src.core.attention.agy_conversation import agy_pid_under, conversation_for_pane
from src.core.copilot.conversation import conversation_for_pane as copilot_conversation_for_pane
from src.core.attention.codex_gather import gather_codex_evidence, rollout_path_in_sessions
from src.core.attention.codex_pane_home import pane_codex_home
from src.core.approvals import cli_trust
from src.core.approvals.extract import DIALOG_SCROLLBACK_LINES, extract_dialog_scrolled
from src.core.attention.codex_pane import classify_codex_pane
from src.core.attention.codex_reader import CodexEvidence
from src.core.attention.codex_stores import resolve_primary_uuid
from src.core.attention.evidence import Evidence, EvidenceIdentity, FAMILY_CLAUDE, FAMILY_CODEX
from src.core.attention.manifest_reader import read_manifest
from src.core.session_output import escape_notices
from src.core.attention.pane_markers import classify_pane_tail
from src.core.attention.process_scope import evidence_process_floor
from src.core.attention.prompt_suggestion import PromptSuggestions
from src.core.attention.record_identity import RecordIdentity
from src.core.attention.restart_floor import RestartFloors
from src.core.attention.registry_record import REG_IDLE
from src.core.attention import registry_index as _registry_index_mod
from src.core.attention.registry_index import read_registry_index
from src.core.attention.resolve import resolve_attention
from src.core.attention.screen_demand import ScreenDemand, decide, stays_sticky
from src.core.attention.screen_read import CAPTURE_TIMEOUT_SECONDS, capture_screen, read_screen
from src.core.attention.screen_reuse import ScreenReuse
from src.core.attention.startup_screen import StartupScreenMemory, read_startup_screen
from src.core.attention.startup_undecoded import UndecodedStartupWatch
from src.core.claude_config.profile_roots import registry_file_path
from src.core.attention.output_holders import open_file_path
from src.core.background_work.measured import (
    STATE_NONE, STATE_RUNNING, UNREADABLE, ProcessSnapshot, measure_background,
)
from src.core.background_work.open_count import BackgroundCountReader
from src.core.background_work.servers import ServerProbe
from src.core.attention.watcher import WatchTarget
from src.core.hosts.identity import is_remote_backend
from src.core.hosts.remote_attention import RemotePass, read_remote_evidence
from src.core.resource_push.pane_facts_watch import PaneFactsWatch
from src.core.listing_attention import attention_reads_for_name
from src.core.session_agent_evidence import choose_agent_evidence, recorded_launch_family
from src.core.session_status import LIVENESS_LIVE, resolve_listing_liveness
from src.core.session_status_map import listing_proves_alive
from src.core.session_status_seed_read import read_instance_row
from src.core.subagents.parked_work import ParkedWorkReader
from src.core.subagents.reader import subagents_dir_for
from src.core.subagents.tally import SubagentTallyCache, process_start_for
from src.core.session_rotate.conversation_size import ConversationSizeCache
from src.core.skill_fires.tally import SkillTallyCache
from src.core.stuck.allow_store import configured_patterns as _stuck_allow_patterns
from src.core.stuck.monitor import StuckMonitor
from src.core.timers.tally import TimerTallyCache

logger = structlog.get_logger()
PROCESS_SNAPSHOT_MAX_AGE_SECONDS = 10.0
AGY_PRUNE_INTERVAL_SECONDS = 60.0


class AttentionEvidenceReader:

    def __init__(
        self, manager: Any,
        instance_for: Callable[[str], Tuple[Optional[str], Optional[int]]],
        publish_status_map: Optional[Callable[[Any], None]] = None,
        restart_floors: Optional[RestartFloors] = None,
        watch_codex_rollouts: Callable[[], bool] = lambda: False,
        ask_open: Callable[[str], bool] = lambda key: False,
        record_identity: Optional[RecordIdentity] = None,
        screens: Optional[ScreenReuse] = None,
        new_screens: Optional[Any] = None,
    ) -> None:
        self._manager = manager
        self._new_screens = new_screens
        self._restart_floors = restart_floors
        self._watch_codex_rollouts = watch_codex_rollouts
        self._publish_status_map = publish_status_map
        self._instance_for = instance_for
        self._lock = threading.Lock()
        self._pass_at: Optional[datetime] = None
        self._status_map: Any = None
        self._registry_index: Any = None
        self._wrappers: Any = None
        self._instances: Any = None
        self._parents_at: Optional[datetime] = None
        self._snapshot: ProcessSnapshot = UNREADABLE
        self._snapshot_signature: tuple = ()
        self._snapshot_taken_at: float = 0.0
        self._last_agy_prune_at: float = 0.0
        self._fresh_next: bool = False
        self._subagents = SubagentTallyCache()
        self._timers = TimerTallyCache()
        self._skills = SkillTallyCache()
        self._sizes = ConversationSizeCache()
        self._parked = ParkedWorkReader()
        self._background = BackgroundCountReader()
        self._servers = ServerProbe()
        self._stuck = StuckMonitor(allow_source=_stuck_allow_patterns, is_server=self._servers.server_state)
        self._paths: Dict[str, Tuple[str, ...]] = {}
        self._transcripts: Dict[str, Tuple[str, str]] = {}
        self._codex_rollouts: Dict[str, str] = {}
        self._agy_transcripts: Dict[str, str] = {}
        self._startup_screens = StartupScreenMemory()
        self._undecoded_startup = UndecodedStartupWatch()
        self._remote = RemotePass()
        self._pane_facts = PaneFactsWatch()
        self._screens = screens if screens is not None else ScreenReuse()
        self._demand = ScreenDemand()
        self._shell_settle = ShellSettle()
        self._suggestions = PromptSuggestions()
        self._ask_open = ask_open
        self._owns_record_identity = record_identity is not None
        self._record_identity = record_identity if record_identity is not None else _registry_index_mod._IDENTITY

    PASS_REUSE_SECONDS = 0.75

    def prepare_pass(self, now: datetime, *, allow_reuse: bool = False) -> None:
        self._pass(now, allow_reuse=allow_reuse)

    def _pass(self, now: datetime, *, allow_reuse: bool = False) -> Tuple[Any, Any, Any]:
        with self._lock:
            reusable = (
                allow_reuse
                and self._pass_at is not None
                and self._status_map is not None
                and 0.0 <= (now - self._pass_at).total_seconds() < self.PASS_REUSE_SECONDS
            )
            if self._pass_at != now and not reusable:
                status_map = self._manager._build_tmux_status_map()
                registry_index = read_registry_index()
                wrappers = self._manager._wrappers_reader()
                self._status_map = status_map
                if self._publish_status_map is not None:
                    self._publish_status_map(status_map)
                self._registry_index = registry_index
                if self._owns_record_identity:
                    self._record_identity.refresh(
                        (record.pid, record.proc_start) for record in (registry_index or {}).values()
                        if getattr(record, "known", False) and getattr(record, "proc_start", None))
                else:
                    unproven = [
                        (record.pid, record.proc_start) for record in (registry_index or {}).values()
                        if getattr(record, "known", False) and getattr(record, "proc_start", None)
                        and self._record_identity.proven(record.pid, record.proc_start) is None
                    ]
                    if unproven:
                        self._record_identity.refresh(unproven)
                self._wrappers = wrappers
                self._instances = self._read_instances(status_map)
                if getattr(status_map, "complete", False):
                    self._screens.retain_only(
                        (getattr(status_map, "socket", None), name) for name in status_map
                    )
                self._pass_at = now
            return self._status_map, self._registry_index, self._wrappers

    def _read_instances(self, status_map: Any) -> Any:
        if not getattr(status_map, "complete", False):
            return None
        names = [name for name in status_map.keys() if name]
        if not names:
            return None
        index = self._manager._instance_index_for_listing(
            socket=self._manager.tmux_socket_name(), names=names
        )
        return (index, frozenset(names)) if getattr(index, "complete", False) else None

    def _stored_rows(self, name: str, epoch: Optional[int], session_id: str) -> Tuple[dict, dict]:
        with self._lock:
            instances = self._instances
        if instances is not None and name in instances[1]:
            index = instances[0]
            row = read_instance_row(self._manager, name, epoch, session_id=session_id, index=index)
            return row or {}, index.row_identity(name, epoch) or {}
        row = read_instance_row(self._manager, name, epoch, session_id=session_id)
        return row or {}, self._manager._identity_for_instance(name, epoch) or {}

    def read_fresh(self, target: WatchTarget, now: datetime) -> Optional[Evidence]:
        with self._lock:
            self._snapshot_taken_at = 0.0
            self._fresh_next = True
        return self(target, now, force_screen=True)

    def __call__(self, target: WatchTarget, now: datetime, *,
                 force_screen: bool = False) -> Optional[Evidence]:
        evidence = self._gather(target, now, force_screen=force_screen)
        if evidence is None or evidence.identity is None:
            return evidence
        return replace(evidence, stuck=self._stuck_for(target.session_id, evidence, now))

    def _stuck_for(self, session_id: str, evidence: Evidence, now: datetime) -> Any:
        if evidence.agent_family not in (None, FAMILY_CLAUDE, FAMILY_CODEX) or evidence.tmux_liveness != LIVENESS_LIVE:
            return None
        try:
            with self._lock:
                paths = self._transcripts.get(session_id)
            return self._stuck.evaluate(
                session_id, evidence, transcript_path=Path(paths[0]) if paths else None,
                rollout_path=self.rollout_for(session_id), snapshot=lambda: self._process_snapshot(now), now=now)
        except Exception as exc:  # noqa: BLE001
            logger.warning("stuck_monitor_failed", session_id=session_id, error_type=type(exc).__name__)
            return None

    def _gather(self, target: WatchTarget, now: datetime, *,
                force_screen: bool = False) -> Optional[Evidence]:
        backend = self._manager._registry.backends.get(target.session_id)
        if is_remote_backend(backend):
            return read_remote_evidence(self._manager, self._remote, target.session_id,
                                        backend, now)
        name, epoch = self._instance_for(target.session_id)
        if not name:
            return None
        socket = getattr(backend, "socket_name", None)
        status_map, registry_index, wrappers = self._pass(now)
        proved = listing_proves_alive(status_map, name, backend_socket=socket)
        pane_row = status_map.get(name, {}) if proved else {}
        measured_epoch = pane_row.get("created_at_epoch")
        if epoch is not None and measured_epoch is not None and epoch != measured_epoch:
            return None
        epoch = measured_epoch if measured_epoch is not None else epoch
        if pane_row:
            self._pane_facts.observe(target.session_id, pane_row)
        liveness = resolve_listing_liveness(
            exists=True if proved else None, pane_status=pane_row.get("status")
        )
        row, identity = self._stored_rows(name, epoch, target.session_id)
        session = self._manager._registry.sessions.get(target.session_id)
        chosen = choose_agent_evidence(
            memory_agent_type=getattr(session, "agent_type", None),
            memory_from_fingerprint=getattr(session, "agent_type_via_fingerprint", False),
            row_agent_type=identity.get("agent_type"),
            row_family_source=identity.get("agent_family_source"),
        )
        family, _ = resolve_family_for_display(
            chosen.agent_type, wrappers, from_fingerprint=chosen.from_fingerprint,
            from_process=chosen.from_process,
        )
        recorded = recorded_launch_family(
            row_agent_family=identity.get("agent_family"),
            row_family_source=identity.get("agent_family_source"),
            row_agent_type=identity.get("agent_type"),
            effective_agent_type=chosen.agent_type,
        )
        if recorded is not None:
            family = recorded[0]
        family_name = family.name if family else None
        shell_only = None
        no_agent = None
        flip_to_shell = False
        if liveness == LIVENESS_LIVE:
            table = self._process_snapshot(now)
            shell_only = pane_runs_only_shell(pane_row.get("pid"), table)
            panes = pane_row.get("pane_pids") or [pane_row.get("pid")]
            no_agent = panes_run_no_agent(panes, table) if recorded is None else None
            settled = self._shell_settle.settled(
                target.session_id, True if (shell_only is True or no_agent is True) else shell_only, table)
            flip_to_shell = family_name in (None, FAMILY_CLAUDE) and settled
        uuid = row.get("claude_session_uuid")
        cwd = row.get("working_dir") or getattr(session, "working_dir", None)
        floors = self._restart_floors
        restarted_at = floors.floor_for(target.session_id) if floors is not None else None
        registry, transcript = attention_reads_for_name(
            name, registry_index=registry_index, session_started_epoch=epoch,
            claude_session_uuid=uuid if family_name != FAMILY_CODEX else None,
            working_dir=str(cwd) if cwd else None, now=now,
            pane_id=pane_row.get("pane_id"), pane_pid=pane_row.get("pid"),
            process_parents=lambda: self._process_parents(now),
            process_floor_at=restarted_at,
        )
        if registry.known and (flip_to_shell or shell_only is True or no_agent is True):
            flip_to_shell, shell_only, no_agent = False, None, None
        if flip_to_shell:
            family_name = FAMILY_SHELL
        picked_uuid = None
        codex = None
        codex_home = pane_codex_home(socket, name) if family_name == FAMILY_CODEX else None
        if family_name == FAMILY_CODEX:
            pane_pid = pane_row.get("pid")
            measured_uuid = None
            if pane_pid is not None:
                measured_uuid = resolve_primary_uuid(
                    codex_home, pane_current_path=str(cwd or ""), pane_title="",
                    pane_pid=pane_pid, process_parents=self._process_parents(now),
                )
                if measured_uuid and measured_uuid != uuid:
                    picked_uuid = measured_uuid
                    uuid = measured_uuid
            codex = (gather_codex_evidence(
                measured_uuid, codex_home=codex_home, now=now
            ) if measured_uuid else None) or CodexEvidence()
        elif registry.instance_present:
            uuid = registry.session_uuid or registry.record_session_uuid or uuid
        started = process_start_for(registry, uuid)
        subagents = self._subagents.tally(
            family_name, uuid, str(cwd) if cwd else None, started, now,
        )
        parked = None
        conversation_bytes = None
        background_open = None
        background_process = None
        leftovers = None
        skill_source = None
        last_prompt_from_agent: Optional[bool] = None
        if family_name == FAMILY_CODEX and uuid:
            skill_source = rollout_path_in_sessions(codex_home, uuid)
            last_prompt_from_agent = last_prompt_from_agent_codex(skill_source)
        if family_name == FAMILY_CODEX:
            self._remember_codex_rollout(target.session_id, skill_source)
        if family_name in (None, FAMILY_CLAUDE):
            transcript_path = self._subagents.transcript_path(uuid, str(cwd) if cwd else None)
            skill_source = transcript_path
            last_prompt_from_agent = last_prompt_from_agent_claude(transcript_path)
            conversation_bytes = self._sizes.size(transcript_path)
            self._remember_paths(target.session_id, registry, transcript_path)
            claude_pid = registry.pid if started is not None else None
            background_open = self._background.read(
                transcript_path,
                claude_pid=claude_pid,
                process_parents=self._process_parents(now),
                process_started_at=started, now=now,
            )
            leftovers = self._background.read_leftovers(
                transcript_path,
                claude_pid=claude_pid,
                process_parents=self._process_parents(now),
                process_started_at=started, now=now,
            )
            parked = self._parked.read(
                family_name, transcript_path,
                registry, transcript, now, process_started_at=started,
                process_parents=lambda: self._process_parents(now),
                skip_task_ids=leftovers or frozenset(),
                process_commands=lambda: self._process_snapshot(now).commands,
            )
            self._subagents.note_parked(uuid, parked)
            if family_name == FAMILY_CLAUDE or registry.known:
                background_process = measure_background(
                    claude_pid, self._process_snapshot(now), stdout_of=lambda pid: open_file_path(pid, 1),
                    is_server=self._servers.is_server,
                )
        agent_bind_uuid = None
        if liveness == LIVENESS_LIVE and family_name != FAMILY_CODEX and not registry.known and pane_row.get("pid") is not None:
            snapshot = self._process_snapshot(now)
            measured = conversation_for_pane(pane_row.get("pid"), snapshot.parents, snapshot.commands)
            measured = measured or copilot_conversation_for_pane(pane_row.get("pid"), snapshot.parents, snapshot.commands)
            if measured and measured != uuid:
                agent_bind_uuid = measured
        timers = self._timers.tally(
            family_name, uuid, str(cwd) if cwd else None, registry, now,
        )
        skills = self._skills.tally(family_name, skill_source)
        evidence = Evidence(
            tmux_liveness=liveness, agent_family=family_name,
            registry=registry, transcript=transcript, pane=None, codex=codex,
            now=now, identity=EvidenceIdentity(socket, name, epoch, pane_row.get("pid"), uuid),
            codex_bind_uuid=picked_uuid, agent_bind_uuid=agent_bind_uuid, subagents=subagents, timers=timers, skills=skills,
            parked_work=parked, background_open=background_open, conversation_bytes=conversation_bytes,
            background_process=background_process, background_leftovers=leftovers,
            process_floor_at=evidence_process_floor(epoch, restarted_at), shell_only=shell_only, no_agent=no_agent,
            last_prompt_from_agent=last_prompt_from_agent,
        )
        seen: list = []
        if liveness == LIVENESS_LIVE and family_name not in (None, FAMILY_CLAUDE, FAMILY_CODEX):
            snapshot = self._process_snapshot(now)

            def screen() -> Optional[str]:
                seen.append(self._screen_text(socket, name, pane_row))
                return seen[-1]

            manifest = read_manifest(
                pane_row.get("pid"), snapshot, screen,
                escape_notices.NOTICES.status_for(target.session_id))
            agy_bg_process = evidence.background_process
            agy_bg_open = evidence.background_open
            if manifest is not None and manifest.cli == "agy":
                from src.core.agy import transcripts as agy_transcripts

                agy_cid = agent_bind_uuid or uuid
                agy_path = agy_transcripts.transcript_path(agy_cid) if agy_cid else None
                agy_path_str = str(agy_path) if agy_path is not None else None
                self._remember_agy_transcript(target.session_id, agy_path_str)
                last_prompt_from_agent = last_prompt_from_agent_agy(agy_path_str)
                agy_pid = agy_pid_under(pane_row.get("pid"), snapshot.parents, snapshot.commands)
                if agy_pid is not None:
                    agy_bg_process = measure_background(
                        agy_pid, snapshot, stdout_of=lambda pid: open_file_path(pid, 1),
                        is_server=self._servers.is_server, agent_kind="agy",
                    )
                    if agy_bg_process.state in (STATE_RUNNING, STATE_NONE):
                        agy_bg_open = agy_bg_process.count
            evidence = replace(
                evidence, manifest=manifest,
                background_process=agy_bg_process, background_open=agy_bg_open,
                dialog=cli_trust.decode(seen[-1]) if seen and seen[-1] else None,
                last_prompt_from_agent=last_prompt_from_agent,
            )
        if liveness != LIVENESS_LIVE or family_name not in (None, FAMILY_CLAUDE, FAMILY_CODEX):
            out = replace(evidence, startup_screen=self._startup_screen(
                target.session_id, None, evidence, None, pane_row, now))
            self._note_screen(target.session_id, out, seen[-1] if seen else None)
            return out
        return self._with_screen(target, evidence, socket, name, pane_row, now, force_screen)

    def _with_screen(self, target: WatchTarget, evidence: Evidence, socket: Optional[str], name: str,
                     pane_row: dict, now: datetime, forced: bool) -> Evidence:
        registry = evidence.registry
        paneless = resolve_attention(evidence)
        mono = time.monotonic()
        decision = decide(
            family=evidence.agent_family, registry=registry,
            identity_proven=self._record_identity.proven(registry.pid, registry.proc_start),
            ask_open=self._ask_open(target.key), paneless=paneless,
            sticky=self._demand.sticky(target.session_id),
            seconds_since_read=self._demand.since_read(target.session_id, mono), forced=forced,
            seconds_since_status=(now - registry.status_updated_at).total_seconds()
            if getattr(registry, "status_updated_at", None) and now.tzinfo is not None else None)
        logger.debug("attention_screen_decision", session_id=target.session_id, read=decision.read,
                     reason=decision.reason, registry_status=registry.status if registry.known else None,
                     paneless_state=paneless.state, paneless_tier=paneless.tier)
        if not decision.read:
            skipped = replace(evidence, screen_decision=decision, startup_screen=self._startup_screen(
                target.session_id, None, evidence, None, pane_row, now),
                prompt_suggestion=self._suggestion(target.session_id, evidence, None, socket, name))
            self._note_screen(target.session_id, skipped, None)
            return skipped
        text = self._screen_text(socket, name, pane_row)
        self._stuck.pane.record(target.session_id, text, now, claude=evidence.agent_family != FAMILY_CODEX)
        pane = dialog = None
        codex = evidence.codex
        more = lambda: self._capture(socket, name, DIALOG_SCROLLBACK_LINES)  # noqa: E731
        if text is not None and evidence.agent_family == FAMILY_CODEX:
            codex = replace(codex, pane=classify_codex_pane(text))
            if codex.pane.approval_dialog or codex.pane.trust_dialog or "Update available" in text:
                dialog = extract_dialog_scrolled(text, FAMILY_CODEX, more)
        elif text is not None:
            pane = classify_pane_tail(text.splitlines())
            if (pane.shows_dialog or pane.trust_dialog or not registry.instance_present
                    or (registry.known and registry.waiting_for)):
                dialog = extract_dialog_scrolled(text, FAMILY_CLAUDE, more)
        startup_screen = self._startup_screen(target.session_id, text, evidence, pane, pane_row, now)
        self._undecoded_startup.observe(target.session_id, evidence.identity.instance, startup_screen, dialog=dialog,
                                        family=evidence.agent_family)
        sticky = stays_sticky(text=text, pane=codex.pane if codex is not None else pane, dialog=dialog,
                              startup_screen=startup_screen, paneless=paneless, registry=registry)
        self._demand.record_read(target.session_id, mono, sticky)
        out = replace(evidence, pane=pane, codex=codex, dialog=dialog, startup_screen=startup_screen,
                      screen_decision=decision,
                      prompt_suggestion=self._suggestion(target.session_id, evidence, text, socket, name))
        self._note_screen(target.session_id, out, text)
        return out

    def _note_screen(self, session_id: str, evidence: Evidence, text: Optional[str]) -> None:
        if self._new_screens is None:
            return
        try:
            self._new_screens.observe(session_id, evidence.identity.instance, text, evidence)
        except (ValueError, TypeError, AttributeError) as exc:
            logger.warning("new_screen_observe_failed", session_id=session_id, error=type(exc).__name__)

    def _suggestion(self, session_id: str, evidence: Evidence, text: Optional[str], socket: Optional[str],
                    name: str) -> Optional[str]:
        if evidence.agent_family == FAMILY_CODEX:
            return None
        registry = evidence.registry
        return self._suggestions.update(
            session_id, idle=bool(registry.known and registry.status == REG_IDLE), screen=text,
            read_row=lambda row: self._capture(socket, name, row=row))

    def _startup_screen(self, session_id: str, text: Optional[str], evidence: Evidence, pane: Any,
                        pane_row: dict, now: datetime) -> Any:
        return read_startup_screen(
            self._startup_screens, session_id, text=text, registry=evidence.registry, pane=pane,
            pane_pid=pane_row.get("pid"), snapshot=lambda: self._process_snapshot(now),
            instance=evidence.identity.instance, now=now)

    def set_skill_probe(self, probe: Any) -> None:
        self._skills.set_probe(probe)

    def _remember_paths(self, session_id: str, registry: Any, transcript: Any) -> None:
        paths = []
        if registry.pid is not None:
            paths.append(registry_file_path(registry.pid))
        if transcript is not None:
            paths += [str(transcript), str(subagents_dir_for(transcript))]
        with self._lock:
            self._paths[session_id] = tuple(paths)
            if transcript is None:
                self._transcripts.pop(session_id, None)
            else:
                self._transcripts[session_id] = (str(transcript), str(subagents_dir_for(transcript)))

    def paths_for(self, session_id: str) -> Optional[Tuple[str, str]]:
        with self._lock:
            return self._transcripts.get(session_id)

    def _remember_codex_rollout(self, session_id: str, rollout: Optional[str]) -> None:
        with self._lock:
            if rollout:
                self._codex_rollouts[session_id] = rollout
            else:
                self._codex_rollouts.pop(session_id, None)

    def rollout_for(self, session_id: str) -> Optional[str]:
        with self._lock:
            return self._codex_rollouts.get(session_id)

    def _remember_agy_transcript(self, session_id: str, path: Optional[str]) -> None:
        with self._lock:
            if path:
                self._agy_transcripts[session_id] = path
            else:
                self._agy_transcripts.pop(session_id, None)

    def agy_transcript_for(self, session_id: str) -> Optional[str]:
        with self._lock:
            return self._agy_transcripts.get(session_id)

    def watch_paths(self, session_ids: Set[str]) -> Dict[str, Tuple[str, ...]]:
        self._pane_facts.retain(session_ids)
        self._stuck.retain(session_ids)
        self._demand.retain_only(session_ids)
        self._shell_settle.retain_only(session_ids)
        self._suggestions.retain_only(session_ids)
        with self._lock:
            self._paths = {k: v for k, v in self._paths.items() if k in session_ids}
            self._transcripts = {k: v for k, v in self._transcripts.items() if k in session_ids}
            self._codex_rollouts = {k: v for k, v in self._codex_rollouts.items() if k in session_ids}
            self._agy_transcripts = {k: v for k, v in self._agy_transcripts.items() if k in session_ids}
            watched = dict(self._paths)
            if self._watch_codex_rollouts():
                for session_id, rollout in self._codex_rollouts.items():
                    watched[session_id] = watched.get(session_id, ()) + (rollout,)
            for session_id, agy_path in self._agy_transcripts.items():
                watched[session_id] = watched.get(session_id, ()) + (agy_path,)
            return watched

    def _process_parents(self, now: datetime) -> dict[int, int]:
        return self._process_snapshot(now).parents  # type: ignore[return-value]

    def _process_snapshot(self, now: datetime) -> ProcessSnapshot:
        from src.core.claude_resume_argv import SHARED_TABLE_MAX_AGE_SECONDS, list_process_table

        prune_pids: Optional[set] = None
        with self._lock:
            if self._parents_at != now:
                signature = self._process_signature()
                aged = time.monotonic() - self._snapshot_taken_at
                reusable = (
                    self._snapshot is not UNREADABLE
                    and signature == self._snapshot_signature
                    and aged < PROCESS_SNAPSHOT_MAX_AGE_SECONDS
                )
                if not reusable:
                    max_age = 0.0 if self._fresh_next else SHARED_TABLE_MAX_AGE_SECONDS
                    self._fresh_next = False
                    rows = list_process_table(max_age=max_age)
                    self._snapshot = UNREADABLE if not rows else ProcessSnapshot(
                        parents={row.pid: row.ppid for row in rows},
                        commands={row.pid: row.command for row in rows},
                    )
                    self._snapshot_signature = signature
                    now_mono = time.monotonic()
                    self._snapshot_taken_at = now_mono
                    if (
                        self._snapshot is not UNREADABLE
                        and now_mono - self._last_agy_prune_at >= AGY_PRUNE_INTERVAL_SECONDS
                    ):
                        self._last_agy_prune_at = now_mono
                        prune_pids = set(self._snapshot.parents.keys())
                self._parents_at = now
            snap = self._snapshot
        if prune_pids:
            try:
                from pathlib import Path
                from src.config import settings
                from src.core.agy import state as agy_state

                agy_state.prune(Path(settings.get_state_dir()), prune_pids)
            except Exception:  # noqa: BLE001
                pass
        return snap

    def _process_signature(self) -> tuple:
        pane_pids = frozenset(
            row.get("pid") for row in (self._status_map or {}).values() if isinstance(row, dict)
        )
        registry_pids = frozenset(
            getattr(record, "pid", None) for record in (self._registry_index or {}).values()
        )
        marks = []
        for path in sorted({p for paths in self._paths.values() for p in paths if not p.endswith(".jsonl")}):
            try:
                st = os.stat(path)
            except OSError:
                marks.append((path, None))
                continue
            marks.append((path, st.st_mtime_ns, st.st_size))
        return (pane_pids, registry_pids, tuple(marks))

    def _screen_text(self, socket: Optional[str], name: str, pane_row: dict) -> Optional[str]:
        return read_screen(self._screens, (socket, name), pane_row, lambda: self._capture(socket, name))

    @staticmethod
    def _capture(socket: Optional[str], name: str, history: int = 0, row: Optional[int] = None) -> Optional[str]:
        return capture_screen(socket, name, history, row)
