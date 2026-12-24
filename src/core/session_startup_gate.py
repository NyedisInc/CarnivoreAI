
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional, Pattern, Tuple, Union

from src.core.approvals import live_dialog
from src.core.attention.key_hints import hint_regex
from src.core.screens.catalog import (
    FAMILY_CLAUDE,
    FAMILY_CODEX,
    FEED_STARTUP_GATE,
    READER_STARTUP_MARKERS,
    register as register_screen,
)



GATE_READY: str = "ready"

GATE_AWAITING: str = "awaiting_startup_prompt"

GATE_UNKNOWN: str = "unknown"

ALL_STARTUP_GATES: tuple[str, ...] = (GATE_READY, GATE_AWAITING, GATE_UNKNOWN)


STARTUP_HOOK_GRACE_SECONDS: int = 20

STARTUP_TAIL_LINES: int = 200

STARTUP_TAIL_RECHECK_SECONDS: int = 30



Marker = Union[str, Pattern[str]]

SCREEN_TRUST: str = "trust"
SCREEN_OAUTH: str = "oauth_login"
SCREEN_CODEX_TRUST: str = "codex_trust"
SCREEN_EXTERNAL_IMPORTS: str = "external_imports"
SCREEN_MCP_SERVER: str = "mcp_server"
SCREEN_BYPASS_PERMISSIONS: str = "bypass_permissions"
SCREEN_RESUME_PICKER: str = "resume_picker"
SCREEN_ONBOARDING_THEME: str = "onboarding_theme"
SCREEN_LOGIN_METHOD: str = "login_method"
SCREEN_DEV_CHANNELS: str = "dev_channels"
SCREEN_CHROME: str = "chrome_extension"
SCREEN_EFFORT_NUDGE: str = "effort_nudge"
SCREEN_CODEX_UPDATE: str = "codex_update"
SCREEN_ACCOUNT_COPY: str = "account_copy"
SCREEN_HELD_PEER_MESSAGE: str = "held_peer_message"
SCREEN_UNRECOGNIZED: str = "unrecognized"

SHARED_FOOTER_MARKER: Pattern[str] = hint_regex(r"Enter to confirm · Esc to cancel")

STARTUP_SCREEN_MARKERS: tuple[tuple[str, Marker], ...] = (
    (SCREEN_TRUST, "Quick safety check: Is this a project you created or one you trust?"),
    (SCREEN_TRUST, "Claude Code'll be able to read, edit, and execute files here."),
    (SCREEN_TRUST, re.compile(r"Yes, I trust this folder", re.M)),
    (SCREEN_TRUST, re.compile(r"^[ \t]*Trust this (?:folder|repository)(?: and your home folder)?\?[ \t]*$", re.M)),
    (SCREEN_TRUST, re.compile(r"Yes, I trust this repository")),
    (SCREEN_OAUTH, re.compile(r"claude\.com/cai/oauth/authorize")),
    (SCREEN_CODEX_TRUST, "Do you trust the contents of this directory?"),
    (SCREEN_EXTERNAL_IMPORTS, re.compile(r"Allow\s+external\s+CLAUDE\.md\s+file\s+imports\?")),
    (SCREEN_EXTERNAL_IMPORTS, re.compile(r"Yes,\s+allow\s+external\s+imports")),
    (SCREEN_MCP_SERVER, re.compile(r"New\s+MCP\s+server\s+found\s+in\s+this\s+project")),
    (SCREEN_MCP_SERVER, re.compile(r"Continue\s+without\s+using\s+this\s+MCP\s+server")),
    (SCREEN_MCP_SERVER, re.compile(r"\d+\s+new\s+MCP\s+servers\s+found\s+in\s+this\s+project")),
    (SCREEN_BYPASS_PERMISSIONS, re.compile(r"WARNING:\s+Claude\s+Code\s+running\s+in\s+Bypass\s+Permissions\s+mode")),
    (SCREEN_RESUME_PICKER, hint_regex(r"Ctrl\+A\s+to\s+show\s+all\s+projects")),
    (SCREEN_ONBOARDING_THEME, re.compile(r"Choose\s+the\s+text\s+style\s+that\s+looks\s+best\s+with\s+your\s+terminal")),
    (SCREEN_LOGIN_METHOD, re.compile(r"Select\s+login\s+method:")),
    (SCREEN_DEV_CHANNELS, re.compile(r"WARNING:\s+Loading\s+development\s+channels")),
    (SCREEN_CHROME, re.compile(r"Claude\s+in\s+Chrome\s+extension\s+detected")),
    (SCREEN_EFFORT_NUDGE, re.compile(r"change\s+this\s+any\s+time\s+with\s+/effort")),
    (SCREEN_EFFORT_NUDGE, re.compile(r"estimated\s+cost\s+of\s+\S+\s+\(the\s+default\)")),
    (SCREEN_CODEX_UPDATE, re.compile(r"Update\s+available\s*[·•]\s*\S+\s*(?:→|->)\s*\S+\s+Release\s+notes:")),
    (SCREEN_CODEX_UPDATE, re.compile(r"Update\s+now\s+\(runs\s+`[^`]+`\)\s+\d\.\s+Skip\b")),
    (SCREEN_ACCOUNT_COPY, re.compile(r"This\s+session\s+belongs\s+to\s+another\s+account")),
    (SCREEN_ACCOUNT_COPY, re.compile(r"Copy\s+this\s+session\s+to\s+\S+@\S+\?")),
    (SCREEN_TRUST, SHARED_FOOTER_MARKER),
)

STARTUP_PROMPT_MARKERS: tuple[Marker, ...] = tuple(marker for _, marker in STARTUP_SCREEN_MARKERS)

_CODEX_STARTUP_KINDS: frozenset[str] = frozenset({SCREEN_CODEX_TRUST, SCREEN_CODEX_UPDATE})
for _kind in dict.fromkeys(kind for kind, _marker in STARTUP_SCREEN_MARKERS):
    register_screen(_kind, family=FAMILY_CODEX if _kind in _CODEX_STARTUP_KINDS else FAMILY_CLAUDE,
                    reader=READER_STARTUP_MARKERS, feed=FEED_STARTUP_GATE)


def _marker_hits(marker: Marker, text: str) -> bool:
    if isinstance(marker, str):
        return marker in text
    return marker.search(text) is not None


_MAX_LINES_AFTER_STARTUP_MARKER: int = 30

_ACTIVE_SESSION_CHROME: Pattern[str] = re.compile(
    r"(?m)(?:"
    r"^\s*(?:auto|plan|accept-edits)\s+·\s+.*(?:quota\s+\d+%|▓|░)|"
    r"⏵⏵\s*(?:bypass permissions|auto mode)\s+on\b|"
    r"Ask Codex to do anything|"
    r"^\s*[✻✳✢✶]\s*(?:Cooked|Worked|Churned|Baked|Brewed|Cogitated|Sautéed)\s+for\b"
    r")",
    re.I,
)


def _family_allows_kind(family: Optional[str], kind: str) -> bool:
    if not family:
        return True
    fam = str(family).strip().lower()
    if fam == FAMILY_CLAUDE:
        return kind not in _CODEX_STARTUP_KINDS
    if fam == FAMILY_CODEX:
        return kind in _CODEX_STARTUP_KINDS
    return False


def _last_marker_end(kind: str, text: str) -> Optional[int]:
    best: Optional[int] = None
    for marker_kind, marker in STARTUP_SCREEN_MARKERS:
        if marker_kind != kind:
            continue
        if isinstance(marker, str):
            at = text.rfind(marker)
            end = (at + len(marker)) if at >= 0 else None
        else:
            end = max((m.end() for m in marker.finditer(text)), default=None)
        if end is not None and (best is None or end > best):
            best = end
    return best


def _counts(kind: str, text: str) -> bool:
    if kind == SCREEN_ACCOUNT_COPY:
        offset = last_marker_offset(SCREEN_ACCOUNT_COPY, text)
        return offset is not None and live_dialog.live_at_offset(text, offset)
    end = _last_marker_end(kind, text)
    if end is None:
        return False
    after = text[end:]
    if _ACTIVE_SESSION_CHROME.search(after) is not None:
        return False
    non_blank_after = sum(1 for ln in after.splitlines() if ln.strip())
    return non_blank_after <= _MAX_LINES_AFTER_STARTUP_MARKER


def startup_screen_kind(text: Optional[str], *, family: Optional[str] = None) -> Optional[str]:
    if not text:
        return None
    from src.core.approvals.held_peer_message import is_owner_screen

    if is_owner_screen(text.splitlines()):
        return None
    for kind, marker in STARTUP_SCREEN_MARKERS:
        if _family_allows_kind(family, kind) and _marker_hits(marker, text) and _counts(kind, text):
            return kind
    return None


def last_marker_offset(kind: str, text: str) -> Optional[int]:
    best: Optional[int] = None
    for marker_kind, marker in STARTUP_SCREEN_MARKERS:
        if marker_kind != kind or marker == SHARED_FOOTER_MARKER:
            continue
        if isinstance(marker, str):
            at = text.rfind(marker)
            hit = at if at >= 0 else None
        else:
            hit = max((m.start() for m in marker.finditer(text)), default=None)
        if hit is not None and (best is None or hit > best):
            best = hit
    return best


def lowest_named_marker(text: str) -> Optional[Tuple[str, int]]:
    best: Optional[Tuple[str, int]] = None
    for kind in dict.fromkeys(k for k, m in STARTUP_SCREEN_MARKERS if m != SHARED_FOOTER_MARKER):
        offset = last_marker_offset(kind, text)
        if offset is not None and (best is None or offset > best[1]):
            best = (kind, offset)
    return best


def named_startup_marker_spans(text: Optional[str]) -> list[tuple[str, int, int]]:
    if not text:
        return []
    spans: list[tuple[str, int, int]] = []
    for kind, marker in STARTUP_SCREEN_MARKERS:
        if marker == SHARED_FOOTER_MARKER:
            continue
        if isinstance(marker, str):
            at = text.find(marker)
            if at >= 0:
                spans.append((kind, at, at + len(marker)))
        else:
            found = marker.search(text)
            if found is not None:
                spans.append((kind, found.start(), found.end()))
    return spans


def detect_startup_prompt(tail: Optional[str], *, family: Optional[str] = None) -> Optional[bool]:
    if tail is None:
        return None
    return any(
        _family_allows_kind(family, kind) and _marker_hits(marker, tail) and _counts(kind, tail)
        for kind, marker in STARTUP_SCREEN_MARKERS
    )


def should_capture_tail(
    *,
    pane_alive: Optional[bool],
    first_hook_at: Optional[datetime],
    instance_age_seconds: Optional[float],
    grace_seconds: int = STARTUP_HOOK_GRACE_SECONDS,
    tail_age_seconds: Optional[float] = None,
    recheck_seconds: int = STARTUP_TAIL_RECHECK_SECONDS,
) -> bool:
    if pane_alive is not True:
        return False
    if first_hook_at is not None:
        return False
    if instance_age_seconds is None:
        return False
    if instance_age_seconds < grace_seconds:
        return False
    if tail_age_seconds is not None and tail_age_seconds < recheck_seconds:
        return False
    return True


def resolve_startup_gate(
    *,
    pane_alive: Optional[bool],
    first_hook_at: Optional[datetime],
    instance_age_seconds: Optional[float],
    tail: Optional[str],
    grace_seconds: int = STARTUP_HOOK_GRACE_SECONDS,
    remembered_match: Optional[bool] = None,
    family: Optional[str] = None,
) -> str:
    if first_hook_at is not None:
        return GATE_READY
    if pane_alive is None:
        return GATE_UNKNOWN
    if pane_alive is False:
        return GATE_READY
    if instance_age_seconds is None:
        return GATE_UNKNOWN
    if instance_age_seconds < grace_seconds:
        return GATE_UNKNOWN
    matched = detect_startup_prompt(tail, family=family)
    if matched is None:
        matched = remembered_match
    if matched is None:
        return GATE_UNKNOWN
    return GATE_AWAITING if matched else GATE_READY
