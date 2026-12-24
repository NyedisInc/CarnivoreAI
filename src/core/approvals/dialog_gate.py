
from __future__ import annotations

import asyncio
import copy
from typing import Any, Awaitable, Callable, NamedTuple, Optional, Tuple

import structlog

from src.core.agent_manifests import engine
from src.core.agy.identity import info_is_agy
from src.core.approvals.extract import FAMILY_CODEX, FAMILY_CUSTOM, extract_dialog, extract_review
from src.core.approvals.held_peer_message import is_owner_screen
from src.core.approvals.startup_extract import decode_startup_choice
from src.core.attention.login_screen import detect_login_code_screen
from src.core.attention_reader import AttentionEvidenceReader
from src.core.claude_resume_argv import SHARED_TABLE_MAX_AGE_SECONDS, list_process_table
from src.core.hosts.identity import is_remote_info
from src.core.session_delivery.input_box import box_span
from src.core.session_startup_gate import GATE_AWAITING, GATE_READY, startup_screen_kind
from src.core.session_status import STATUS_QUESTION
from src.core.sessions import foreground_family

logger = structlog.get_logger()

OPEN = "open"
CLEAR = "clear"
UNREADABLE = "unreadable"

AGENT_FAMILIES = frozenset({"claude", "codex"})

Capture = Callable[[str], Awaitable[Optional[str]]]


AGY_SCREENS = ("choose your color scheme:", "terms of service & data use", "do you trust the contents of this project?")


def is_agent_pane(info: Any) -> bool:
    return info.agent_family in AGENT_FAMILIES or info_is_agy(info)


def agy_screen_open(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in AGY_SCREENS)


def from_input_box(text: str) -> str:
    lines = (text or "").splitlines()
    span = box_span(lines)
    if span is None or not (lines[span[0]].startswith("─") and lines[span[0] + 1].startswith(("❯", "!"))):
        return text
    return "\n".join(lines[span[0]:])


class _Program(NamedTuple):

    info: Any
    rules: Tuple[engine.Manifest, ...] = ()
    running: frozenset = frozenset()


def _program(info: Any) -> _Program:
    family = info.agent_family
    pid = getattr(getattr(info, "session", None), "pty_pid", None)
    rows = (list_process_table(max_age=SHARED_TABLE_MAX_AGE_SECONDS) if pid is not None else None) or ()
    if any(row.pid == pid for row in rows):
        near = foreground_family.nearest_families(pid, rows)
        running = near & AGENT_FAMILIES
        found = engine.identify(pid, {r.pid: r.ppid for r in rows}, {r.pid: r.command for r in rows}) if near - running else None
        rules = (found,) if found is not None else ()
    else:
        running, rules = (frozenset(), ()) if family in AGENT_FAMILIES else (AGENT_FAMILIES, engine.manifests())
    if (rules and not running) if family in AGENT_FAMILIES else (family != FAMILY_CUSTOM and (rules or running)):
        info = copy.copy(info)
        info.agent_family = next(iter(running)) if len(running) == 1 and not rules else FAMILY_CUSTOM
        info.startup_gate = GATE_AWAITING if info.startup_gate == GATE_AWAITING else GATE_READY
    return _Program(info, rules, frozenset(running))


async def _default_capture(manager: Any, tmux_name: str) -> Optional[str]:
    return await asyncio.to_thread(AttentionEvidenceReader._capture, manager.tmux_socket_name(), tmux_name)


def row_waits(info: Any) -> bool:
    if info.activity_status == STATUS_QUESTION or info.startup_gate == GATE_AWAITING:
        return True
    return is_agent_pane(info) and info.startup_gate != GATE_READY


async def _with_program(info: Any) -> _Program:
    if info is None or is_remote_info(info):
        return _Program(info)
    return await asyncio.to_thread(_program, info)


async def dialog_verdict(app_state: Any, session_id: str, *, capture: Optional[Capture] = None) -> str:
    manager = app_state.session_manager
    info, rules, running = await _with_program(await manager.get_session_info(session_id=session_id))
    if info is None:
        return UNREADABLE
    if row_waits(info):
        return OPEN
    if not is_agent_pane(info) and info.agent_family != FAMILY_CUSTOM:
        return CLEAR
    tmux_name = info.tmux_session
    if not tmux_name:
        return UNREADABLE
    try:
        text = await (capture(tmux_name) if capture is not None else _default_capture(manager, tmux_name))
    except (OSError, ValueError) as exc:
        logger.warning("dialog_gate_capture_failed", session_id=session_id, error_type=type(exc).__name__)
        return UNREADABLE
    if text is None:
        return UNREADABLE
    asked = any(match is not None and match.state == "blocked" for match in (engine.evaluate(rule, text) for rule in rules))
    text = from_input_box(text)
    readers = {info.agent_family} | running
    words = FAMILY_CODEX if readers == {FAMILY_CODEX} else None
    if (asked or any(extract_dialog(text, family) is not None for family in readers) or startup_screen_kind(text, family=words) is not None
            or (words and decode_startup_choice(text.splitlines()) is not None)
            or extract_review(text) is not None or is_owner_screen(text.splitlines())
            or detect_login_code_screen(text.splitlines())
            or (info_is_agy(info) and agy_screen_open(text))):
        logger.info("dialog_gate_open", session_id=session_id, source="fresh_capture")
        return OPEN
    return CLEAR
