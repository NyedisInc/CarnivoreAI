from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Coroutine, List, Optional, Sequence, Set, Tuple

import structlog

from src.core import resource_push, session_change_notice
from src.core.attention.listing_marks import marks_stamp
from src.core.attention.manager_port import AttentionManager
from src.core.attention.display import activity_hint_for, to_display
from src.core.attention.evidence import FAMILY_CODEX, REASON_QUESTION, STATE_BUSY, STATE_NEEDS_USER, Evidence, EvidenceIdentity
from src.core.attention.ledger import Transition
from src.core.attention.side_effects import AttentionSideEffects
from src.core.attention.codex_pane_home import pane_codex_home
from src.core.attention.toast_detail import detail_for
from src.core.attention import light_paint
from src.core.attention.watcher import AttentionWatcher, Observation, WatchTarget
from src.core.auto_sleep.idle_seed import SeedResult, pick_idle_seed
from src.core.auto_sleep.idle_seed_paths import resolve_agy_seed, resolve_claude_seed, resolve_codex_seed
from src.core.approvals import plugin_approvals, response_questions
from src.core.approvals.inbox import ApprovalsInbox, DialogProvider
from src.core.approvals.waiting_sources import WaitingRegistry
from src.core.approvals.startup_prompt_provider import StartupPromptProvider, journal_writer
from src.core.hook_event_presentation import QUESTION_TOAST_BODY, hook_event_presentation, question_toast_title
from src.core.mcp import pending
from src.core.notifications.sources import toast as toast_source
from src.core.notifications.cards import settle as card_settle
from src.core.notify_caps import retire as caps_retire
from src.core.notifications.sources.approvals import ApprovalsSource
from src.core.session_output import escape_notices
from src.core.session_output import waits as session_waits
from src.core.session_titles import live_rename_wiring
from src.core.session_status import STATUS_FINISHED_UNREAD, STATUS_IDLE, STATUS_QUESTION, STATUS_UNKNOWN
from src.core.timeline import parity as timeline_parity
from src.core.unread_store import UnreadStore
from src.models import SessionRenamedMessage, ToastNewMessage

logger = structlog.get_logger()

Send = Callable[[str, str], None]


def make_announce_rename(send: Send, app_state: Any) -> Callable[[str, str], None]:
    def announce_rename(session_id: str, new_name: str) -> None:
        send(
            session_id,
            SessionRenamedMessage(
                session_id=session_id, new_name=new_name
            ).model_dump_json(),
        )
        session_change_notice.publish(
            app_state,
            session_change_notice.build_rename_notice(
                session_id=session_id, new_name=new_name
            ),
        )

    return announce_rename


def make_list_targets(manager: AttentionManager, effects: AttentionSideEffects) -> Callable[[], Sequence[WatchTarget]]:
    def list_targets() -> Sequence[WatchTarget]:
        targets: List[WatchTarget] = []
        for session_id in manager._registry.listable_ids():
            backend = manager._registry.backends.get(session_id)
            if getattr(backend, "_attention_restarting", False):
                continue
            tmux_name, epoch = effects.instance_for(session_id)
            if not tmux_name:
                continue
            targets.append(
                WatchTarget(
                    session_id=session_id,
                    key=UnreadStore.compose_key(tmux_name, epoch),
                    generation=(id(backend), getattr(backend, "_attention_generation", 0)),
                )
            )
        return targets

    return list_targets


def make_raise_toast(manager: AttentionManager, effects: AttentionSideEffects, send: Send, app_state: Any, get_watcher: Callable[[], AttentionWatcher]) -> Callable[[WatchTarget, str, Transition], None]:
    def raise_toast(
        target: WatchTarget, kind: str, transition: Transition
    ) -> None:
        asking = transition.state == STATE_NEEDS_USER
        if asking:
            effects.withdraw_answered_ask(target, transition)
        title, body = hook_event_presentation(kind, {})
        if kind == "PermissionRequest" and transition.reason == REASON_QUESTION:
            title, body = question_toast_title(transition.verdict.activity_hint), QUESTION_TOAST_BODY
        toast = manager.record_toast(
            session_id=target.session_id,
            kind=kind,
            title=title,
            body=body or None,
            notify_type=toast_source.attention_notify_type(kind, transition.reason),
        )
        observation = get_watcher().observation_for(target.session_id)
        transcript = getattr(getattr(observation, "evidence", None), "transcript", None)
        toast = manager._toast_inbox.describe(
            toast.session_id,
            toast.id,
            detail_for(transition.reason, getattr(transcript, "toast_facts", None)),
        ) or toast
        if asking:
            effects.hold_ask(target, transition, toast)
        payload = ToastNewMessage(toast=toast).model_dump_json()
        send(target.session_id, payload)
        session_change_notice.publish(app_state, json.loads(payload))

    return raise_toast


def idle_seed_thunk(manager: AttentionManager, target: WatchTarget, observation: Observation) -> Callable[[], SeedResult]:

    def _seed() -> SeedResult:
        evidence = observation.evidence
        identity = EvidenceIdentity.coerce(evidence.identity) or EvidenceIdentity(None, None, None, None, None)
        tmux_name, session_started_epoch, uuid = identity.tmux_name, identity.epoch, identity.conversation_uuid
        if evidence.agent_family == FAMILY_CODEX:
            candidates, floor = resolve_codex_seed(
                codex=evidence.codex,
                codex_session_uuid=uuid,
                session_started_epoch=session_started_epoch,
                codex_home=pane_codex_home(identity.socket, tmux_name),
            )
        elif evidence.agent_family == "custom":
            session = manager._registry.sessions.get(target.session_id)
            from src.core.agy.identity import row_is_agy

            is_agy = (
                getattr(getattr(evidence, "manifest", None), "cli", None) == "agy"
                or row_is_agy({"agent_family": "custom", "agent_type": getattr(session, "agent_type", None)})
            )
            if is_agy:
                candidates, floor = resolve_agy_seed(
                    conversation_uuid=uuid,
                    session_started_epoch=session_started_epoch,
                )
            else:
                candidates, floor = [], None
        else:
            session = manager._registry.sessions.get(target.session_id)
            cwd = getattr(session, "working_dir", None)
            from src.config import settings

            candidates, floor = resolve_claude_seed(
                registry=evidence.registry,
                cwd=cwd,
                claude_session_uuid=uuid,
                tmux_name=tmux_name,
                session_started_epoch=session_started_epoch,
                config_path=Path(settings.auth_config_file).expanduser(),
                activity_at=getattr(evidence.transcript, "newest_activity_at", None),
            )
        read_at = manager._unread_store.read_times.get(UnreadStore.compose_key(tmux_name, session_started_epoch)) if tmux_name else None
        return pick_idle_seed(
            now=observation.observed_at, process_started_at=floor,
            candidates=candidates, owner_read_at=read_at,
        )

    return _seed


def make_read_policy(manager: AttentionManager) -> Callable[[WatchTarget], Tuple[bool, Any]]:
    def read_policy(target: WatchTarget) -> Tuple[bool, Any]:
        return (True, manager.notification_policy_stamp(target.session_id))

    return read_policy


def make_fresh_evidence(list_targets: Callable[[], Sequence[WatchTarget]], read_evidence: Any) -> Callable[[str], Any]:
    async def fresh_evidence(session_id: str) -> Optional[Evidence]:
        target = next((t for t in list_targets() if t.session_id == session_id), None)
        if target is None:
            return None
        return await asyncio.to_thread(read_evidence.read_fresh, target, datetime.now(timezone.utc))

    return fresh_evidence


def _wire_owner_links(inbox: ApprovalsInbox) -> None:
    from src.config import settings  # noqa: PLC0415
    from src.core.mcp.events.approval_push import ApprovalPush  # noqa: PLC0415
    from src.core.mcp.events.dispatcher import get_dispatcher  # noqa: PLC0415

    def base_url() -> Optional[str]:
        try:
            return settings.load_auth_config().mcp.owner_link_base_url
        except (ValueError, OSError):
            return None

    push = ApprovalPush(get_inbox=lambda: inbox, get_dispatcher=get_dispatcher, base_url=base_url)
    inbox.on_gain_ids(push.on_gain)
    inbox.on_lose_ids(push.on_lost)


def build_inbox(manager: AttentionManager, app_state: Any, get_watcher: Callable[[], AttentionWatcher]) -> Tuple[ApprovalsInbox, Callable[[], Path]]:
    inbox = ApprovalsInbox(lambda frame: session_change_notice.publish(app_state, frame))
    inbox.register(DialogProvider(get_watcher, lambda: manager))

    def journal_state_dir() -> Path:
        from src.config import settings

        return settings.get_state_dir()

    inbox.register(StartupPromptProvider(get_watcher, lambda: manager,
                                         on_first_seen=journal_writer(journal_state_dir, get_watcher)))
    agent_actions = pending.get_store()
    inbox.register(pending.AgentActionProvider(agent_actions, lambda: manager))
    agent_actions.subscribe(inbox.refresh)
    rq_store = response_questions.get_store()
    inbox.register(response_questions.ResponseQuestionProvider(rq_store, lambda: manager))

    def _on_response_question_change(session_id: str) -> None:
        inbox.refresh()
        watcher = get_watcher()
        obs = watcher.observation_for(session_id) if watcher is not None else None
        if rq_store.is_waiting(session_id):
            display = STATUS_QUESTION
        elif obs is not None:
            ident = getattr(getattr(obs, "evidence", None), "identity", None)
            tname = getattr(ident, "tmux_name", None)
            epoch = getattr(ident, "epoch", None)
            unread = bool(manager._is_unread(tname, epoch)) if tname else False
            display = to_display(obs.verdict, unread=unread, tmux_status=STATUS_UNKNOWN)
        else:
            return
        session_change_notice.publish_attention_status(
            app_state, manager, session_id,
            activity_status=display, light_status=display, to_listeners=True,
        )
        publisher = getattr(app_state, "listing_publisher", None)
        if publisher is not None:
            publisher.wake()

    rq_store.subscribe(_on_response_question_change)
    waiting = WaitingRegistry(on_change=inbox.refresh)
    inbox.register(waiting)
    plugin_approvals.register(waiting, app_state)
    if app_state is not None:
        app_state.waiting_sources = waiting
    resource_push.add_topic_listener(resource_push.topics.BEAST_MODE, inbox.refresh)
    if app_state is not None:
        app_state.approvals_inbox = inbox
    inbox.on_gain_ids(ApprovalsSource(get_watcher, lambda: manager, pending.get_store).on_gain)
    inbox.on_lose_ids(caps_retire.on_lost)
    inbox.on_lose_ids(card_settle.on_lost)
    _wire_owner_links(inbox)
    return inbox, journal_state_dir


@dataclass(frozen=True)
class ObservationHooks:

    inbox: ApprovalsInbox
    history: Any
    died_tracker: Any
    beast_prompts: Any
    auto_answer: Any
    pipeline_feed: Any
    raise_skill_notice: Callable[[WatchTarget, Any], None]
    raise_stall_notice: Callable[[WatchTarget, Any], None]
    raise_login_notice: Callable[[WatchTarget, Any], None] = lambda target, observation: None
    raise_stuck_notice: Callable[[WatchTarget, Any], None] = lambda target, observation: None
    raise_rotate_offer: Callable[[WatchTarget, Any], None] = lambda target, observation: None
    state_audit: Any = None
    new_screens: Any = None


@dataclass
class ObservationMemos:

    published: dict[str, tuple] = field(default_factory=dict)
    marks: dict[str, tuple] = field(default_factory=dict)
    painted: dict[str, str] = field(default_factory=dict)


def make_on_pass_end(manager: AttentionManager, hooks: ObservationHooks, memos: ObservationMemos) -> Callable[[], None]:
    seen: Set[Tuple[str, str]] = set()

    def guarded(sweep: str, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception as exc:
            key = (sweep, type(exc).__name__)
            emit = logger.debug if key in seen else logger.warning
            seen.add(key)
            emit("attention_pass_sweep_failed", sweep=sweep, error=str(exc), error_type=key[1])

    def prune_memos() -> None:
        for session_id in set(memos.published) - manager._registry.sessions.keys():
            del memos.published[session_id]
            memos.marks.pop(session_id, None)
            memos.painted.pop(session_id, None)

    def on_pass_end() -> None:
        guarded("prune_memos", prune_memos)
        guarded("auto_answer_forget", lambda: hooks.auto_answer.forget(manager._registry.sessions.keys()))
        guarded("inbox_refresh", hooks.inbox.refresh)
        if hooks.new_screens is not None:
            guarded("new_screens", lambda: hooks.new_screens.retain(manager._registry.sessions.keys()))
        if hooks.state_audit is not None:
            guarded("state_audit", lambda: hooks.state_audit.end_pass(manager._registry.sessions.keys()))

    return on_pass_end


def make_on_observation(
    manager: AttentionManager, app_state: Any, effects: AttentionSideEffects, hooks: ObservationHooks,
    idle_clock: Optional[Any], memos: Optional[ObservationMemos] = None,
) -> Callable[[WatchTarget, Observation], None]:
    history, died_tracker = hooks.history, hooks.died_tracker
    beast_prompts, auto_answer, pipeline_feed = hooks.beast_prompts, hooks.auto_answer, hooks.pipeline_feed
    raise_skill_notice, raise_stall_notice = hooks.raise_skill_notice, hooks.raise_stall_notice
    raise_login_notice, raise_rotate_offer = hooks.raise_login_notice, hooks.raise_rotate_offer
    raise_stuck_notice = hooks.raise_stuck_notice
    memos = memos if memos is not None else ObservationMemos()
    published, marks = memos.published, memos.marks

    async def mirror_native(session_id: str) -> None:
        from src.core.crosstalk.native_mirror import mirror

        info = await manager.get_session_info(session_id=session_id)
        if info is not None:
            await mirror(SimpleNamespace(state=app_state), info)

    mirror_tasks: Set["asyncio.Task[None]"] = set()

    def mirror_done(task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            logger.warning('crosstalk_native_mirror_failed', error_type=type(task.exception()).__name__)

    def on_observation(target: WatchTarget, observation: Observation) -> None:
        history.on_observation(target, observation)
        if hooks.state_audit is not None:
            hooks.state_audit.observe(target.session_id, observation)
        died_tracker.observe(target, observation)
        beast_prompts.on_observation(target, observation)
        auto_answer.on_observation(target, observation)
        effects.on_observation(target, observation)
        live_rename_wiring.on_observation(app_state, target.session_id, observation)
        findings = getattr(getattr(observation.evidence, "skills", None), "tripwire", ())
        if findings:
            raise_skill_notice(target, findings)
        raise_stall_notice(target, getattr(getattr(observation.evidence, "subagents", None), "long_stalled", ()))
        raise_login_notice(target, observation)
        raise_stuck_notice(target, observation)
        raise_rotate_offer(target, observation)
        verdict = observation.verdict
        if verdict.state == STATE_BUSY:
            response_questions.get_store().on_busy(target.session_id)
        decision = getattr(observation.evidence, "screen_decision", None)
        logger.debug("attention_status_decided", session_id=target.session_id, state=verdict.state,
                     reason=verdict.reason, tier=verdict.tier, stale=observation.stale,
                     screen_read=getattr(decision, "read", None), screen_reason=getattr(decision, "reason", None))
        name, epoch = effects.instance_for(target.session_id)
        unread = bool(manager._is_unread(name, epoch)) if name else False
        display = to_display(verdict, unread=unread, tmux_status=STATUS_UNKNOWN)
        if display in (STATUS_IDLE, STATUS_FINISHED_UNREAD) and response_questions.get_store().is_waiting(target.session_id):
            display = STATUS_QUESTION
        pipeline_feed.on_observation(target.session_id, observation, display)
        escape_notices.NOTICES.on_observation(
            target.session_id, display, observation.evidence.agent_family,
            getattr(observation.evidence.identity, "tmux_name", None))
        if idle_clock is not None:
            idle_clock.observe(
                target.session_id, target.key,
                to_display(verdict, unread=False, tmux_status=STATUS_UNKNOWN),
                verdict.activity_hint or activity_hint_for(observation.evidence.registry),
                observation.observed_at,
                seed=idle_seed_thunk(manager, target, observation),
                unread=unread,
            )
        mark_stamp = marks_stamp(observation.evidence)
        if marks.get(target.session_id, mark_stamp) != mark_stamp:
            publisher = getattr(app_state, 'listing_publisher', None)
            if publisher is not None:
                publisher.wake()
        marks[target.session_id] = mark_stamp
        light = light_paint.light_of(observation, unread=unread)
        paint = display if (light is None or display == STATUS_QUESTION) else light.activity_status
        stamp = (display, verdict.reason, verdict.tier, verdict.activity_hint, unread)
        raw_moved = published.get(target.session_id) != stamp
        if raw_moved or paint != memos.painted.get(target.session_id, display):
            session_change_notice.publish_attention_status(
                app_state, manager, target.session_id,
                activity_status=display, light_status=paint, to_listeners=raw_moved,
            )
        memos.painted[target.session_id] = paint
        if raw_moved:
            published[target.session_id] = stamp
            git_watch = getattr(app_state, 'git_status_watch', None)
            if git_watch is not None:
                git_watch.on_status(target.session_id, display)
            dispatcher = getattr(app_state, 'crosstalk_dispatcher', None)
            if dispatcher is not None:
                dispatcher.on_status(target.session_id, display)
                spawn_held(mirror_native(target.session_id), mirror_tasks, mirror_done)
            messaging = getattr(app_state, 'messaging', None)
            if messaging is not None:
                messaging.on_status(target.session_id, display)
            session_waits.REGISTRY.on_status(target.session_id, display)
        timeline_parity.PARITY.on_observation(target.session_id, observation.evidence, display)

    return on_observation


def spawn_held(coro: Coroutine[Any, Any, None], held: Set["asyncio.Task[None]"],
               on_done: Callable[["asyncio.Task[None]"], None]) -> "asyncio.Task[None]":
    task = asyncio.create_task(coro)
    held.add(task)
    task.add_done_callback(held.discard)
    task.add_done_callback(on_done)
    return task
