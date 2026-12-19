
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional

import structlog

logger = structlog.get_logger()

NOTE_OUTER_SECONDS: float = 1800.0
NOTE_SHORT_SECONDS: float = 180.0
STAGE_NEW: str = "new"
STAGE_FIRST: str = "first_answered"
STAGE_DONE: str = "done"


@dataclass
class LaunchNote:

    tmux_name: str
    account_id: str
    noted_at: float
    moved: bool = True
    pane_pid: Optional[int] = None
    stage: str = STAGE_NEW
    first_seen: Optional[float] = None
    resume_id: Optional[str] = None
    quiet_readings: int = 0
    running_seen: int = 0
    declined: bool = False


_NOTES: Dict[str, LaunchNote] = {}
_LOCK = threading.Lock()


def same_profile(first: Optional[str], second: Optional[str]) -> bool:
    def canon(value: Optional[str]) -> Optional[str]:
        return os.path.realpath(os.path.expanduser(value)) if value else None

    return canon(first) == canon(second)


def note_launch(tmux_name: str, account_id: str, *, moved: bool = True, now: Optional[float] = None) -> LaunchNote:
    note = LaunchNote(tmux_name, account_id, time.monotonic() if now is None else now, moved=moved)
    with _LOCK:
        _NOTES[tmux_name] = note
    logger.info("account_move_noted", tmux_name=tmux_name, account_id=account_id, moved=moved)
    return note


def forget(tmux_name: str) -> None:
    with _LOCK:
        _NOTES.pop(tmux_name, None)


def clear() -> None:
    with _LOCK:
        _NOTES.clear()


def claim(tmux_name: str, pane_pid: Optional[int], *, now: Optional[float] = None) -> Optional[LaunchNote]:
    if pane_pid is None:
        return None
    moment = time.monotonic() if now is None else now
    with _LOCK:
        note = _NOTES.get(tmux_name)
        if note is None or moment - note.noted_at > NOTE_OUTER_SECONDS:
            return None
        if note.pane_pid is None:
            note.pane_pid, note.first_seen = pane_pid, moment
        if note.pane_pid != pane_pid or moment - (note.first_seen or moment) > NOTE_SHORT_SECONDS:
            return None
        return note


def has_note(tmux_name: str, *, now: Optional[float] = None) -> bool:
    moment = time.monotonic() if now is None else now
    with _LOCK:
        note = _NOTES.get(tmux_name)
        return note is not None and not note.declined and moment - note.noted_at <= NOTE_OUTER_SECONDS


def mark_declined(tmux_name: str) -> None:
    with _LOCK:
        note = _NOTES.get(tmux_name)
        if note is not None:
            note.declined = True


def saw_running_at_press(tmux_name: str, running: bool) -> int:
    with _LOCK:
        note = _NOTES.get(tmux_name)
        if note is None:
            return 0
        note.running_seen = note.running_seen + 1 if running else 0
        return note.running_seen


QUIET_READINGS_TO_DROP: int = 2


def launch_seen_running(tmux_name: str, running: bool = True) -> None:
    with _LOCK:
        note = _NOTES.get(tmux_name)
        if note is None or note.stage != STAGE_NEW or note.first_seen is not None:
            return
        note.quiet_readings = note.quiet_readings + 1 if running else 0
        if note.quiet_readings >= QUIET_READINGS_TO_DROP:
            del _NOTES[tmux_name]


def bind_resume(tmux_name: str, resume_id: str) -> bool:
    with _LOCK:
        note = _NOTES.get(tmux_name)
        if note is None:
            return False
        if note.resume_id is None:
            note.resume_id = resume_id
        return note.resume_id == resume_id


def advance(tmux_name: str, stage: str) -> None:
    with _LOCK:
        note = _NOTES.get(tmux_name)
        if note is not None:
            note.stage = stage


def email_of_account(account_id: str, *, read: Optional[Callable[[str], Optional[str]]] = None) -> Optional[str]:
    from src.config.provider_accounts import profile_dir_for
    from src.core.account_switch import launch_env, session_pin
    from src.core.account_switch.active import find_account
    from src.core.provider_ledger.credentials import read_claude_identity

    try:
        accounts = session_pin.all_accounts(launch_env._config_path())
    except (FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("account_email_unreadable", error_type=type(exc).__name__)
        return None
    account = find_account(accounts, account_id, "claude")
    if account is None:
        return None
    directory = profile_dir_for(account)
    if read is not None:
        return read(directory)
    identity = read_claude_identity(directory)
    return identity.email if identity is not None else None
