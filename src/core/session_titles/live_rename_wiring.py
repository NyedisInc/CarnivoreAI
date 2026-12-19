
from __future__ import annotations

import asyncio
import functools
import time
from typing import Any, Callable, FrozenSet, List, Optional, Protocol, Set

import structlog

from src.core.agent_families import resolve_agent_type
from src.core.session_delivery.input_lock import KEYSTROKES
from src.core.session_titles.live_rename import (
    BOX_DRAFT,
    BOX_EMPTY,
    FAMILY_CLAUDE,
    LIVE_RENAMES,
    RECENT_TYPING_SECONDS,
    SOURCE_BROWSER,
    SOURCE_RETRY,
    LiveRenameFailed,
    LiveRenameNotReady,
    LiveRenameQueue,
    LiveRenameSendError,
    LiveRenameUnreachable,
    prompt_box_state,
)
from src.core.attention.evidence import STATE_DONE_IDLE, STATE_UNKNOWN
from src.core.session_titles import live_rename_clear, live_rename_exit
from src.core.session_titles.live_rename_delivery import CaptureFn, LiveRenameDeliverer, SendFn, mark_write_started
from src.core.session_titles.remote_control_reconnect import RECONNECTS, Reconnector
from src.core.session_titles.remote_control_wiring import build_ports, schedule_after_delivery

logger = structlog.get_logger()

ROUTE_LIVE: str = "live_pending"
RETRY_ROUTE_LIVE: str = "live_queued"
RETRY_ROUTE_LEAD: str = "lead_skipped"
RETRY_ROUTE_PUSH: str = "push"
RETRY_ROUTE_ECHO: str = "echo_held"
OWNER_TYPING: str = "owner_typing"

_TASKS: Set["asyncio.Task[Any]"] = set()


class SessionLookup(Protocol):

    def get_session(self, session_id: str) -> Optional[Any]:
        pass

    def get_backend(self, session_id: str) -> Optional[Any]:
        pass


class PaneLiveness(Protocol):

    def is_alive(self) -> bool:
        pass


PushFn = Callable[[str, str, str], str]


def live_family(registry: SessionLookup, session_id: str, wrappers: List[Any]) -> Optional[str]:
    record = registry.get_session(session_id)
    if record is None or registry.get_backend(session_id) is None:
        return None
    family, _explicit = resolve_agent_type(record.agent_type, wrappers)
    return family.name


def route_rename(registry: SessionLookup, push: PushFn, session_id: str, tmux_name: str, label: str, *,
                 wrappers: List[Any], queue: LiveRenameQueue = LIVE_RENAMES) -> str:
    if live_family(registry, session_id, wrappers) == FAMILY_CLAUDE:
        fallback = functools.partial(_run_off_loop, functools.partial(push, session_id, tmux_name, label))
        if queue.queue(session_id, label, source=SOURCE_BROWSER, fallback=fallback) is not None:
            return ROUTE_LIVE
    return push(session_id, tmux_name, label)


def _is_swarm_lead(session_id: str, tmux_name: Optional[str]) -> bool:
    from src.core.swarm import lead_identity  # noqa: PLC0415

    rank = lead_identity.resolve_pane(tmux_name or "", (session_id,)).rank
    return rank in lead_identity.UPPER_RANKS or rank == lead_identity.UNKNOWN


def retry_route(registry: SessionLookup, session_id: str, label: str, fallback: Callable[[], object], *,
                wrappers_reader: Callable[[], List[Any]], queue: LiveRenameQueue = LIVE_RENAMES) -> str:
    if live_family(registry, session_id, wrappers_reader()) != FAMILY_CLAUDE:
        return RETRY_ROUTE_PUSH
    record = registry.get_session(session_id)
    if _is_swarm_lead(session_id, record.tmux_session if record is not None else None):
        logger.info("live_rename_retry_skipped_lead", session_id=session_id)
        return RETRY_ROUTE_LEAD
    if queue.is_echo(session_id, label):
        return RETRY_ROUTE_ECHO
    queued = queue.queue(session_id, label, source=SOURCE_RETRY, fallback=functools.partial(_run_off_loop, fallback))
    if queued is None:
        return RETRY_ROUTE_PUSH
    queue.note_retry_routed(session_id, label)
    return RETRY_ROUTE_LIVE


def note_retry_exhausted(session_id: str, label: str, *, queue: LiveRenameQueue = LIVE_RENAMES) -> None:
    if queue.first_exhaustion(session_id, label):
        logger.warning("live_rename_retry_exhausted", session_id=session_id, label=label,
                       note="the retry's attempts are spent; the running claude keeps its old name")


def _run_off_loop(call: Callable[[], object]) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        call()
        return
    task = loop.create_task(asyncio.to_thread(call))
    _TASKS.add(task)
    task.add_done_callback(_settled)


def typed_recently(registry: SessionLookup, session_id: str) -> bool:
    record = registry.get_session(session_id)
    age = KEYSTROKES.age(record.tmux_session if record is not None else None)
    return age is not None and age < RECENT_TYPING_SECONDS


async def _capture_text(backend: Any) -> Optional[str]:
    from src.core.session_delivery.send_guard import capture_pane  # noqa: PLC0415

    raw = await capture_pane(backend)
    return raw.decode("utf-8", "replace") if raw is not None else None


def _capture_for(registry: SessionLookup) -> CaptureFn:

    async def capture(session_id: str) -> Optional[str]:
        backend = registry.get_backend(session_id)
        return await _capture_text(backend) if backend is not None else None

    return capture


@functools.lru_cache(maxsize=1)
def _code_sets() -> "tuple[FrozenSet[str], FrozenSet[str]]":
    from src.core.session_one_shot_gate import BUDGET_HELD, DIALOG_UNREADABLE, PANE_DIALOG_OPEN, PANE_NOT_AN_AGENT  # noqa: PLC0415
    from src.core.sessions.guarded_paste import (  # noqa: PLC0415
        BEFORE_WRITE_CODES, INPUT_BOX_BUSY, INPUT_BOX_UNREAD, PASTE_NOT_SETTLED, SESSION_GONE, SESSION_NOT_FOUND,
    )
    from src.core.swarm.lead_typing import PASTE_CODE as LEAD_SHELL_ESCAPE  # noqa: PLC0415

    never_clears = frozenset({SESSION_NOT_FOUND, SESSION_GONE, PANE_NOT_AN_AGENT, LEAD_SHELL_ESCAPE})
    retry = (BEFORE_WRITE_CODES | {PANE_DIALOG_OPEN, DIALOG_UNREADABLE, BUDGET_HELD, INPUT_BOX_BUSY, INPUT_BOX_UNREAD,
                                   PASTE_NOT_SETTLED, OWNER_TYPING}) - never_clears
    return never_clears, retry


def _lead_shell_escape() -> str:
    from src.core.swarm.lead_typing import PASTE_CODE  # noqa: PLC0415

    return PASTE_CODE


def refusal_error(code: str) -> LiveRenameSendError:
    never_clears, retry = _code_sets()
    if code in never_clears:
        return LiveRenameUnreachable(code, pane_runs_claude=code == _lead_shell_escape())
    if code in retry:
        return LiveRenameNotReady(code)
    return LiveRenameFailed(code)


def _send_for(app_state: Any) -> SendFn:

    async def send(session_id: str, text: str) -> None:
        from src.core.session_one_shot_gate import QUIET_REFUSALS, OneShotRefused  # noqa: PLC0415
        from src.core.sessions import guarded_paste  # noqa: PLC0415

        options = guarded_paste.GateOptions(idle_only=True, require_empty_input=True, fresh_dialog_check=True)
        token = QUIET_REFUSALS.set(True)
        taken: List[str] = []
        try:
            gated = await guarded_paste.check_through_gates(app_state, session_id, text, options)

            async def strict_gate() -> None:
                await gated.gate()
                age = KEYSTROKES.age(gated.session.tmux_session)
                if age is not None and age < RECENT_TYPING_SECONDS:
                    raise OneShotRefused(OWNER_TYPING, "a viewer typed into the pane moments ago")
                box = prompt_box_state(await _capture_text(gated.backend))
                if box != BOX_EMPTY:
                    raise OneShotRefused(guarded_paste.INPUT_BOX_BUSY if box == BOX_DRAFT else guarded_paste.INPUT_BOX_UNREAD,
                                         "the input box is not provably empty")
                mark_write_started()

            async def take_back() -> bool:
                taken.append(await _clear_returned(app_state, gated, session_id, text))
                return taken[-1] == live_rename_clear.CLEARED

            await guarded_paste.paste_gated(gated._replace(gate=strict_gate), session_id, take_back=take_back)
        except guarded_paste.PasteRefused as refusal:
            if refusal.code == guarded_paste.RETURNED_TO_BOX:
                logger.warning("live_rename_returned_to_box", session_id=session_id, box=taken[-1] if taken else None,
                               note="the /rename was not submitted (something else was typed in the box); not typed again")
            raise refusal_error(refusal.code) from refusal
        finally:
            QUIET_REFUSALS.reset(token)

    return send


async def _clear_returned(app_state: Any, gated: Any, session_id: str, text: str) -> str:
    registry: SessionLookup = app_state.services.registry
    return await live_rename_clear.clear_our_text(
        gated.backend, gated.session.tmux_session, text, capture=_capture_text,
        typed_recently=lambda: typed_recently(registry, session_id))


def _spawn(coro: Any) -> bool:
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        return False
    _TASKS.add(task)
    task.add_done_callback(_settled)
    return True


def _reconnector_for(app_state: Any) -> Reconnector:
    registry: SessionLookup = app_state.services.registry
    ports = build_ports(registry, capture=_capture_for(registry), send=_send_for(app_state),
                        typed_recently=functools.partial(typed_recently, registry))
    return Reconnector(ports)


def _reconnect_tick(app_state: Any, session_id: str, observation: Any) -> None:
    if not RECONNECTS.restored:
        RECONNECTS.restored = True
        restore = RECONNECTS.restore(time.time())
        if not _spawn(restore):
            restore.close()
            RECONNECTS.restored = False
    if session_id in RECONNECTS.late_watch:
        sweep = _reconnector_for(app_state).sweep(session_id)
        if not _spawn(sweep):
            sweep.close()
    if session_id not in RECONNECTS.pending:
        return
    reconnector = _reconnector_for(app_state)
    if reconnector.wants_attempt(session_id, state=observation.verdict.state, stale=observation.stale):
        step = reconnector.step(session_id)
        if not _spawn(step):
            step.close()


def on_observation(app_state: Any, session_id: str, observation: Any, *, queue: LiveRenameQueue = LIVE_RENAMES) -> None:
    _reconnect_tick(app_state, session_id, observation)
    pending = queue.pending_for(session_id)
    if pending is None or queue.in_flight(session_id):
        return
    registry: SessionLookup = app_state.services.registry
    registry_family = live_family(registry, session_id, app_state.services.session_manager._wrappers_reader())
    if registry_family is None:
        queue.drop_undelivered(pending, "session_asleep_or_gone", push=True)
        return
    if queue.expire(session_id, time.time()):
        return
    family = observation.evidence.agent_family or registry_family
    if family != FAMILY_CLAUDE:
        queue.drop_undelivered(pending, "not_a_claude_session", push=True)
        return
    if observation.verdict.state != STATE_DONE_IDLE:
        due = queue.due(session_id, time.time()) if observation.verdict.state == STATE_UNKNOWN or observation.stale else None
        if due is not None:
            measure = live_rename_exit.check(registry, queue, due)
            if not _spawn(measure):
                measure.close()
        return
    deliverer = LiveRenameDeliverer(queue, _capture_for(registry), _send_for(app_state),
                                    functools.partial(typed_recently, registry),
                                    functools.partial(schedule_after_delivery, _reconnector_for(app_state), _spawn))
    state, stale = observation.verdict.state, observation.stale
    if not deliverer.wants_attempt(session_id, state=state, stale=stale):
        return
    try:
        task = asyncio.get_running_loop().create_task(
            deliverer.attempt(session_id, state=state, family=family, stale=stale))
    except RuntimeError as exc:
        logger.debug("live_rename_unscheduled", session_id=session_id, error=str(exc))
        return
    _TASKS.add(task)
    task.add_done_callback(_settled)


def forget_session(session_id: str, backend: Optional[PaneLiveness], *, queue: LiveRenameQueue = LIVE_RENAMES) -> None:
    pane_gone = queue.pending_for(session_id) is not None and (backend is None or not backend.is_alive())
    queue.forget(session_id, "session_removed", push=pane_gone)
    live_rename_exit.forget(session_id)
    RECONNECTS.forget(session_id)


def _settled(task: "asyncio.Task[Any]") -> None:
    _TASKS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.warning("live_rename_attempt_crashed", error=str(task.exception()),
                       error_type=type(task.exception()).__name__)
