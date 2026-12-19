
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Tuple

import structlog

from src.core.session_delivery import input_box
from src.core.session_label import LABEL_MAX_CHARS

logger = structlog.get_logger()

RENAME_COMMAND: str = "/rename"
PENDING_TTL_SECONDS: float = 24 * 60 * 60
MIN_ATTEMPT_INTERVAL_SECONDS: float = 10.0
RECENT_TYPING_SECONDS: float = 30.0
ECHO_TTL_SECONDS: float = 5 * 60.0
FALLBACK_PUSH_HOLD_SECONDS: float = 120.0
LIVE_RENAME_MAX_CHARS: int = LABEL_MAX_CHARS
FAMILY_CLAUDE: str = input_box.FAMILY_CLAUDE

SOURCE_BROWSER: str = "browser_rename"
SOURCE_BRANCH_KEPT: str = "branch_title_kept"
SOURCE_RETRY: str = "rename_retry"

BOX_EMPTY: str = "empty"
BOX_DRAFT: str = "draft"
BOX_UNREAD: str = "unread"

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
_PROMPT_MARKER: str = "❯"


class LiveRenameError(Exception):
    pass


class LiveRenameRefusedName(LiveRenameError):
    pass


class LiveRenameSendError(LiveRenameError):

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LiveRenameNotReady(LiveRenameSendError):
    pass


class LiveRenameUnreachable(LiveRenameSendError):

    def __init__(self, code: str, *, pane_runs_claude: bool = False) -> None:
        super().__init__(code)
        self.pane_runs_claude = pane_runs_claude


class LiveRenameFailed(LiveRenameSendError):
    pass


def sanitize_rename_name(name: Optional[str]) -> str:
    flat = _CONTROL.sub(" ", name or "").strip()[:LIVE_RENAME_MAX_CHARS].rstrip()
    if not flat:
        raise LiveRenameRefusedName("the name is empty once control characters are removed")
    return flat


def rename_command(name: str) -> str:
    return f"{RENAME_COMMAND} {sanitize_rename_name(name)}"


def prompt_box_state(capture: Optional[str]) -> str:
    if not capture:
        return BOX_UNREAD
    lines = [input_box.strip_escapes(raw) for raw in capture.split("\n")]
    span = input_box.box_span(lines)
    if span is None:
        return BOX_UNREAD
    rows = lines[span[0] + 1:span[1]]
    if not rows or not rows[0].strip().startswith(_PROMPT_MARKER):
        return BOX_UNREAD
    text = input_box.box_text(capture)
    if text is None:
        return BOX_UNREAD
    if text:
        return BOX_DRAFT
    return BOX_EMPTY if len(rows) == 1 else BOX_UNREAD


FallbackFn = Callable[[], object]


@dataclass(frozen=True)
class PendingLiveRename:

    session_id: str
    name: str
    queued_at: float
    source: str
    fallback: Optional[FallbackFn] = field(default=None, compare=False, repr=False)


class LiveRenameQueue:

    def __init__(self) -> None:
        self._pending: Dict[str, PendingLiveRename] = {}
        self._in_flight: Dict[str, PendingLiveRename] = {}
        self._last_attempt: Dict[str, float] = {}
        self._typed: Dict[str, Tuple[str, float]] = {}
        self._pushed: Dict[str, Tuple[str, float]] = {}
        self._claude_side: Dict[str, str] = {}
        self._held_from: Dict[str, str] = {}
        self._retry_routed: Dict[str, Tuple[str, bool]] = {}

    def queue(self, session_id: str, name: str, *, source: str, now: Optional[float] = None,
              fallback: Optional[FallbackFn] = None) -> Optional[PendingLiveRename]:
        try:
            clean = sanitize_rename_name(name)
        except LiveRenameRefusedName:
            logger.info("live_rename_not_queued", session_id=session_id, source=source, reason="empty_name")
            return None
        older, typing = self._pending.get(session_id), self._in_flight.get(session_id)
        latest = older or typing
        if latest is not None and latest.name == clean:
            return latest
        if typing is not None and typing.name == clean:
            self.discard(session_id, "superseded_by_the_name_being_typed")
            return typing
        if session_id not in self._held_from and session_id in self._claude_side:
            self._held_from[session_id] = self._claude_side[session_id]
        pending = PendingLiveRename(session_id, clean, time.time() if now is None else now, source, fallback)
        self._pending[session_id] = pending
        self._last_attempt.pop(session_id, None)
        logger.info("live_rename_queued", session_id=session_id, source=source, superseded=older is not None)
        return pending

    def pending_for(self, session_id: str) -> Optional[PendingLiveRename]:
        return self._pending.get(session_id)

    def in_flight(self, session_id: str) -> bool:
        return session_id in self._in_flight

    def holds(self, session_id: str) -> bool:
        return session_id in self._pending or session_id in self._in_flight

    def held_from(self, session_id: str) -> Optional[str]:
        return self._held_from.get(session_id)

    def note_claude_side(self, session_id: str, name: Optional[str]) -> None:
        clean = (name or "").strip()
        if not clean:
            return
        if self.holds(session_id):
            self._held_from.setdefault(session_id, clean)
        else:
            self._claude_side[session_id] = clean

    def note_agreement(self, session_id: str, title: Optional[str], claude_title: Optional[str]) -> None:
        left, right = (title or "").strip(), (claude_title or "").strip()
        if left and left == right and not self.holds(session_id):
            self.release_guard(session_id)

    def release_guard(self, session_id: str) -> None:
        self._held_from.pop(session_id, None)

    def note_typed(self, session_id: str, name: str, *, now: Optional[float] = None) -> None:
        self._typed[session_id] = (name, time.time() if now is None else now)

    def is_echo(self, session_id: str, name: Optional[str], *, now: Optional[float] = None) -> bool:
        typed = self._typed.get(session_id)
        if typed is None or name is None or typed[0] != name.strip():
            return False
        return (time.time() if now is None else now) - typed[1] < ECHO_TTL_SECONDS

    def forget_echo(self, session_id: str) -> None:
        self._typed.pop(session_id, None)

    def retry_push_pending(self, session_id: str, claude_side: Optional[str], *, now: Optional[float] = None) -> bool:
        pushed = self._pushed.get(session_id)
        if pushed is None:
            return False
        clock = time.time() if now is None else now
        if (claude_side or "").strip() == pushed[0] or clock - pushed[1] > FALLBACK_PUSH_HOLD_SECONDS:
            self._pushed.pop(session_id, None)
            return False
        return True

    def discard(self, session_id: str, reason: str) -> bool:
        dropped = self._pending.pop(session_id, None)
        self._last_attempt.pop(session_id, None)
        if dropped is not None:
            logger.info("live_rename_dropped", session_id=session_id, source=dropped.source, reason=reason)
        return dropped is not None

    def settle(self, pending: PendingLiveRename, reason: str) -> bool:
        if self._pending.get(pending.session_id) is not pending:
            return False
        return self.discard(pending.session_id, reason)

    def delivered(self, pending: PendingLiveRename) -> None:
        sid = pending.session_id
        self.note_typed(sid, pending.name)
        self.settle(pending, "delivered")
        if self.holds(sid):
            self._held_from[sid] = pending.name
        else:
            self.release_guard(sid)

    def drop_undelivered(self, pending: PendingLiveRename, reason: str, *, push: bool) -> bool:
        if not self.settle(pending, reason):
            return False
        sid = pending.session_id
        if not push:
            logger.info("live_rename_dropped_on_running_claude", session_id=sid, reason=reason,
                        note="no push into a live claude; the old-name guard stays until the names agree")
            return True
        self.release_guard(sid)
        if pending.fallback is None:
            logger.info("live_rename_handed_back", session_id=sid, reason=reason, note="no push bound")
            return True
        logger.info("live_rename_falls_back_to_push", session_id=sid, reason=reason)
        self._pushed[sid] = (pending.name, time.time())
        pending.fallback()
        return True

    def holds_retry(self, session_id: str, claude_side: Optional[str]) -> bool:
        pushing = self.retry_push_pending(session_id, claude_side)
        return self.holds(session_id) or pushing

    def settle_if_landed(self, session_id: str, claude_side: Optional[str]) -> bool:
        pending = self._pending.get(session_id)
        if pending is None or session_id in self._in_flight or (claude_side or "").strip() != pending.name:
            return False
        self.settle(pending, "landed")
        self.release_guard(session_id)
        return True

    def expire(self, session_id: str, now: float) -> bool:
        pending = self._pending.get(session_id)
        if pending is None or session_id in self._in_flight or now - pending.queued_at <= PENDING_TTL_SECONDS:
            return False
        return self.drop_undelivered(pending, "expired", push=False)

    def due(self, session_id: str, now: float) -> Optional[PendingLiveRename]:
        pending = self._pending.get(session_id)
        if pending is None or session_id in self._in_flight or self.expire(session_id, now):
            return None
        last = self._last_attempt.get(session_id)
        if last is not None and now - last < MIN_ATTEMPT_INTERVAL_SECONDS:
            return None
        return pending

    def begin(self, pending: PendingLiveRename, now: float) -> None:
        self._in_flight[pending.session_id] = pending
        self._last_attempt[pending.session_id] = now

    def end(self, session_id: str) -> None:
        self._in_flight.pop(session_id, None)

    def note_retry_routed(self, session_id: str, label: str) -> None:
        if self._retry_routed.get(session_id, ("", False))[0] != label:
            self._retry_routed[session_id] = (label, False)

    def first_exhaustion(self, session_id: str, label: str) -> bool:
        routed = self._retry_routed.get(session_id)
        if routed is None or routed[0] != label or routed[1]:
            return False
        self._retry_routed[session_id] = (label, True)
        return True

    def forget(self, session_id: str, reason: str, *, push: bool) -> None:
        pending = self._pending.get(session_id)
        if pending is not None:
            self.drop_undelivered(pending, reason, push=push)
        for entries in (self._pending, self._in_flight, self._last_attempt, self._typed, self._pushed,
                        self._claude_side, self._held_from, self._retry_routed):
            entries.pop(session_id, None)


LIVE_RENAMES: LiveRenameQueue = LiveRenameQueue()
