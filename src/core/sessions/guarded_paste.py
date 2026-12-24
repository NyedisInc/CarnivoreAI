from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, NamedTuple, Optional, Tuple

import structlog

from src.core.account_switch import continue_ready
from src.core.agent_family_display import resolve_family_for_display
from src.core.attention.pane_agent_proof import registered_agent_in_foreground
from src.core.budget_hold.gate import raise_if_held
from src.core.session_delivery import input_box
from src.core.session_delivery.box_guard import PasteBoxBusyError, PasteReturnedToBoxError
from src.core.session_delivery.send_guard import STATE_RETURNED_TO_BOX, PasteStoppedError, read_input_box
from src.core.session_one_shot_gate import (
    DIALOG_UNREADABLE,
    PANE_DIALOG_OPEN,
    QUIET_REFUSALS,
    OneShotRefused,
    StatusUnconfirmed,
    check_can_paste,
    sanitize_body,
)
from src.core.sessions import foreground_family, unsent_alert
from src.core.session_status import KNOWN_SHELL_COMMANDS, STATUS_NOTICE, STATUS_UNKNOWN
from src.core.sessions.errors import SessionError
from src.core.tmux_one_shot import PasteNotSettledError, PasteNotSubmittedError
from src.models.activity_status import RESTING

logger = structlog.get_logger()

PASTE_UNSUPPORTED: str = "paste_unsupported"
PASTE_NOT_SETTLED: str = "paste_not_settled"
PASTE_NOT_SUBMITTED: str = "paste_not_submitted"
INPUT_BOX_BUSY: str = "input_box_busy"
INPUT_BOX_UNREAD: str = "input_box_unread"
RETURNED_TO_BOX: str = "returned_to_box"
DELIVERY_UNCERTAIN: str = "delivery_uncertain"
SESSION_NOT_FOUND: str = "session_not_found"
SESSION_GONE: str = "session_gone"
RECEIVER_INSTANCE_CHANGED: str = "receiver_instance_changed"
PASTE_FAILED: str = "session_paste_failed"
SESSION_ROTATING: str = "session_rotating"

BEFORE_WRITE_CODES = frozenset({SESSION_NOT_FOUND, PANE_DIALOG_OPEN, "pane_not_an_agent", SESSION_GONE,
                                RECEIVER_INSTANCE_CHANGED, PASTE_UNSUPPORTED, "lead_shell_escape", SESSION_ROTATING,
                                INPUT_BOX_BUSY, INPUT_BOX_UNREAD, DIALOG_UNREADABLE})
NOTHING_PASTED_CODES = BEFORE_WRITE_CODES | frozenset({
    PASTE_NOT_SETTLED, "budget_held", "body_has_escape", "body_empty", "body_too_large", "body_not_utf8"})


class PasteRefused(SessionError):

    def __init__(self, code: str, message: str, session_id: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.session_id = session_id

    @property
    def nothing_landed(self) -> bool:
        return self.code in BEFORE_WRITE_CODES

    @property
    def nothing_pasted(self) -> bool:
        return self.code in NOTHING_PASTED_CODES


class PasteSessionNotFound(PasteRefused):
    pass


class PasteFailed(PasteRefused):
    pass


@dataclass(frozen=True)
class PasteResult:

    pasted_bytes: int
    stripped_count: int
    submitted: bool
    sent_text: str


class GatedBody(NamedTuple):

    session: Any
    backend: Any
    clean: Any
    gate: Callable[[], Awaitable[None]]
    pane_command: Optional[str]
    activity_status: Optional[str]
    startup_gate: Optional[str]
    require_empty_input: bool = False
    agent_type: Optional[str] = None
    agent_family: Optional[str] = None
    agent_family_source: Optional[str] = None
    process_family: Optional[str] = None
    session_label: Optional[str] = None


@dataclass(frozen=True)
class GateOptions:

    idle_only: bool = False
    expected_epoch: Optional[int] = None
    expected_uuid: Optional[str] = None
    fresh_dialog_check: bool = False
    require_empty_input: bool = False
    hold_exempt: bool = False
    rotation_continue: bool = False
    owner_words: bool = False
    rotation_job: Optional[str] = None
    last_check: Optional[Callable[[], Awaitable[None]]] = None


def _refuse(code: str, message: str, session_id: str) -> PasteRefused:
    (logger.debug if QUIET_REFUSALS.get() else logger.info)("one_shot_refused", session_id=session_id, code=code, reason=message)
    return PasteRefused(code, message, session_id)


async def read_pane_row(backend: Any, tmux_name: Optional[str]) -> Optional[dict]:
    if not tmux_name:
        return None
    listing = await asyncio.to_thread(backend.list_pane_status_all)
    if not listing.ok or not listing.complete:
        logger.info("one_shot_pane_listing_unusable", tmux_session=tmux_name, reason=listing.reason, refused_rows=listing.refused_rows)
        return None
    for row in listing.sessions:
        if row.get("name") == tmux_name:
            return row
    return None


async def read_pane_signals(backend: Any, tmux_name: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    row = await read_pane_row(backend, tmux_name)
    if row is None:
        return (None, None)
    return (row.get("pane_current_command"), row.get("pane_dead"))


async def _foreground_agent_proven(row: Optional[dict], tmux_name: Optional[str], claude_session_uuid: Optional[str],
                                   agent_type: Optional[str] = None) -> bool:
    if row is None:
        return False
    reads_as_shell = (row.get("pane_current_command") or "").strip() in KNOWN_SHELL_COMMANDS
    if not reads_as_shell and (agent_type or "").strip():
        return False
    return await asyncio.to_thread(
        registered_agent_in_foreground, tmux_name=tmux_name, pane_id=row.get("pane_id"), pane_pid=row.get("pid"),
        session_started_epoch=row.get("created_at_epoch"), claude_session_uuid=claude_session_uuid,
        agent_type=agent_type,
    )


@dataclass(frozen=True)
class _GateRequest:

    app_state: Any
    session_id: str
    session: Any
    backend: Any
    options: GateOptions
    measured: Dict[str, Optional[str]] = field(default_factory=dict)


async def _confirm_same_instance(req: _GateRequest, info: Any) -> None:
    changed = OneShotRefused(RECEIVER_INSTANCE_CHANGED, "receiver is a different pane instance")
    opts = req.options
    if opts.expected_uuid is not None:
        from src.core.crosstalk.directory import _session_details  # noqa: PLC0415
        row_id = info.session_row_id if info is not None else None
        details = await asyncio.to_thread(_session_details, [row_id] if row_id is not None else [])
        if not row_id or details.get(row_id, (None,))[0] != opts.expected_uuid:
            raise changed
    if opts.expected_epoch is not None and (info is None or info.session.tmux_created_epoch != opts.expected_epoch):
        raise changed


async def _screen_refusal(req: _GateRequest) -> str:
    from src.core.approvals.dialog_gate import CLEAR, OPEN, dialog_verdict  # noqa: PLC0415
    verdict = await dialog_verdict(req.app_state, req.session_id)
    if verdict == OPEN:
        raise OneShotRefused(PANE_DIALOG_OPEN, "a dialog is open in the pane right now")
    if verdict != CLEAR:
        raise OneShotRefused(DIALOG_UNREADABLE, "the pane's dialog state could not be read")
    return verdict


async def _ready_prompt_rule(req: _GateRequest, info: Any, status: Optional[str]) -> None:
    opts = req.options
    if not opts.idle_only or status in RESTING:
        return
    if opts.rotation_continue and status == STATUS_UNKNOWN and info.activity_hint is None \
            and await continue_ready.at_empty_prompt(req.app_state.session_manager, info):
        return
    raise OneShotRefused(PANE_DIALOG_OPEN, "crosstalk paste waits for a ready prompt (idle, or finished but unread)")


async def _require_empty_box(backend: Any) -> None:
    box = await read_input_box(backend)
    if box is None:
        raise OneShotRefused(INPUT_BOX_UNREAD, "the pane's input box could not be read")
    if box:
        raise OneShotRefused(INPUT_BOX_BUSY, "the input box already holds text")


async def _one_gate_pass(req: _GateRequest, *, in_lock: bool = False) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    from src.core.approvals.dialog_gate import is_agent_pane  # noqa: PLC0415
    session = req.session
    pane_row = await read_pane_row(req.backend, session.tmux_session)
    pane_command = pane_row.get("pane_current_command") if pane_row else None
    info = await req.app_state.session_manager.get_session_info(session_id=req.session_id)
    await _confirm_same_instance(req, info)
    status = info.activity_status if info is not None else None
    gate_state = info.startup_gate if info is not None else None
    agent_type = info.agent_type if info is not None else session.agent_type
    req.measured["agent_family"] = info.agent_family if info is not None else None
    req.measured["agent_family_source"] = info.agent_family_source if info is not None else None
    req.measured["label"] = info.label if info is not None else None
    if not in_lock:
        req.measured["process_family"] = await foreground_family.measure(pane_row)
    proven = await _foreground_agent_proven(pane_row, session.tmux_session,
                                            info.claude_session_uuid if info is not None else None, agent_type)
    verdict: Optional[str] = None
    try:
        check_can_paste(pane_current_command=pane_command, pane_dead=pane_row.get("pane_dead") if pane_row else None,
                        agent_type=agent_type, activity_status=status, startup_gate=gate_state, foreground_agent_proven=proven)
    except StatusUnconfirmed:
        if status != STATUS_UNKNOWN or info is None or not is_agent_pane(info):
            raise
        verdict = await _screen_refusal(req)
    await _ready_prompt_rule(req, info, status)
    if (req.options.fresh_dialog_check or in_lock or status == STATUS_NOTICE) and verdict is None:
        await _screen_refusal(req)
    raise_if_held(info, exempt=req.options.hold_exempt)
    if in_lock and req.options.require_empty_input:
        await _require_empty_box(req.backend)
    req.measured["agent_type"] = agent_type
    return (pane_command, status, gate_state)


async def check_through_gates(app_state: Any, session_id: str, text: str, options: GateOptions = GateOptions()) -> GatedBody:
    registry = app_state.services.registry
    session = registry.get_session(session_id)
    if session is None:
        raise PasteSessionNotFound(SESSION_NOT_FOUND, f"no session is registered as {session_id!r}", session_id)
    backend = registry.get_backend(session_id)
    if backend is None:
        raise _refuse(SESSION_GONE, "the session has no live backend, so there is no pane to paste into", session_id)
    try:
        clean = sanitize_body(text)
    except OneShotRefused as refusal:
        raise _refuse(refusal.code, refusal.message, session_id) from refusal
    if not options.owner_words:
        from src.core.swarm import lead_typing  # noqa: PLC0415

        if lead_typing.paste_guarded(clean.text):
            why = await asyncio.to_thread(lead_typing.paste_refusal, session_id, session.tmux_session, clean.text)
            if why:
                raise _refuse(lead_typing.PASTE_CODE, why, session_id)
    from src.core.swarm import lead_raw_input  # noqa: PLC0415

    lead_raw_input.note_routed(session.tmux_session, clean.text)
    from src.core.session_rotate import hold as rotation_hold  # noqa: PLC0415

    held_by = rotation_hold.holder(session.tmux_session)
    if held_by is not None and held_by != options.rotation_job:
        raise _refuse(SESSION_ROTATING, "the session is being rotated into a fresh conversation; try again when it is done", session_id)
    req = _GateRequest(app_state, session_id, session, backend, options)

    async def locked_gate() -> None:
        await _one_gate_pass(req, in_lock=True)
        if req.options.last_check is not None:
            await req.options.last_check()

    try:
        pane_command, activity_status, startup_gate = await _one_gate_pass(req)
    except OneShotRefused as refusal:
        raise _refuse(refusal.code, refusal.message, session_id) from refusal
    agent_type = req.measured["agent_type"] if "agent_type" in req.measured else session.agent_type
    return GatedBody(session, backend, clean, locked_gate, pane_command, activity_status, startup_gate,
                     options.require_empty_input, agent_type or "", req.measured.get("agent_family"),
                     req.measured.get("agent_family_source"), req.measured.get("process_family"),
                     req.measured.get("label"))


_DEFAULTED_FAMILY_SOURCES = frozenset({"derived_deepest", "unknown", ""})


def declared_family(agent_type: str, measured_family: Optional[str] = None, measured_source: Optional[str] = None,
                    process_family: Optional[str] = None) -> Optional[str]:
    if process_family:
        return input_box.family_for(process_family)
    if not agent_type.strip():
        return input_box.family_for(agent_type)
    if measured_family and (measured_source or "") not in _DEFAULTED_FAMILY_SOURCES:
        return input_box.family_for(measured_family)
    from src.config import wrapper_reader  # noqa: PLC0415

    family, _source = resolve_family_for_display(agent_type, wrapper_reader.configured_wrappers())
    if family is not None:
        return input_box.family_for(family.name)
    return input_box.family_for(measured_family) if measured_family else None


def _box_reader(backend: Any, family: Optional[str]) -> Optional[Callable[[], Awaitable[Optional[str]]]]:
    if not input_box.guards_box(family):
        return None

    async def read() -> Optional[str]:
        return await read_input_box(backend)

    return read


async def paste_gated(gated: GatedBody, session_id: str, take_back: Optional[Callable[[], Awaitable[bool]]] = None) -> PasteResult:
    session, backend, clean = gated.session, gated.backend, gated.clean
    logger.info("one_shot_paste_accepted", session_id=session_id, tmux_session=session.tmux_session,
                pane_current_command=gated.pane_command, agent_type=session.agent_type, activity_status=gated.activity_status,
                startup_gate=gated.startup_gate, bytes=clean.byte_length, stripped_count=clean.stripped_count)
    family: Optional[str] = None
    try:
        extra: Dict[str, Any] = {"require_empty_input": True} if gated.require_empty_input else {}
        if gated.agent_type is not None:
            family = extra["family"] = declared_family(gated.agent_type, gated.agent_family, gated.agent_family_source, gated.process_family)
        await backend.paste_and_submit(clean.text, gate=gated.gate, **extra)
    except PasteStoppedError as exc:
        returned = exc.state == STATE_RETURNED_TO_BOX
        if not (returned and take_back is not None and await take_back()):
            await unsent_alert.raise_unsent(session.tmux_session, gated.session_label, uncertain=not returned, reader=_box_reader(backend, family))
        raise _refuse(RETURNED_TO_BOX if exc.state == STATE_RETURNED_TO_BOX else DELIVERY_UNCERTAIN, str(exc), session_id) from exc
    except PasteReturnedToBoxError as exc:
        if not (take_back is not None and await take_back()):
            await unsent_alert.raise_unsent(session.tmux_session, gated.session_label, reader=_box_reader(backend, family))
        raise _refuse(RETURNED_TO_BOX, str(exc), session_id) from exc
    except PasteBoxBusyError as exc:
        raise _refuse(INPUT_BOX_BUSY, str(exc), session_id) from exc
    except OneShotRefused as refusal:
        raise _refuse(refusal.code, refusal.message, session_id) from refusal
    except PasteNotSubmittedError as exc:
        reader = _box_reader(backend, family)
        if reader is not None and await reader():
            await unsent_alert.raise_unsent(session.tmux_session, gated.session_label, reader=reader)
        raise _refuse(PASTE_NOT_SUBMITTED, str(exc), session_id) from exc
    except PasteNotSettledError as exc:
        raise _refuse(PASTE_NOT_SETTLED, str(exc), session_id) from exc
    except NotImplementedError as exc:
        raise _refuse(PASTE_UNSUPPORTED, str(exc), session_id) from exc
    except RuntimeError as exc:
        raise PasteFailed(PASTE_FAILED, str(exc), session_id) from exc
    await unsent_alert.clear(session.tmux_session)
    return PasteResult(pasted_bytes=clean.byte_length, stripped_count=clean.stripped_count, submitted=True,
                       sent_text=clean.text)


async def paste_through_gates(app_state: Any, session_id: str, text: str, options: GateOptions = GateOptions()) -> PasteResult:
    gated = await check_through_gates(app_state, session_id, text, options)
    return await paste_gated(gated, session_id)
