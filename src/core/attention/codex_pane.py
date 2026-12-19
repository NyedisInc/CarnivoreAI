
from __future__ import annotations

from typing import Callable, Tuple

from src.core.attention.codex_reader import CodexPaneFacts
from src.core.session_startup_gate import SCREEN_CODEX_TRUST
from src.core.screens.catalog import (
    FAMILY_CODEX,
    FEED_LIGHT,
    FEED_STARTUP_GATE,
    READER_CODEX_PANE,
    SCREEN_CODEX_APPROVAL,
    SCREEN_CODEX_RESTING_PROMPT,
    register as register_screen,
)

RESTING_CORE: str = "Ask Codex to do anything"

_BRAILLE_LO = 0x2800
_BRAILLE_HI = 0x28FF

_SPINNER_GLYPHS = frozenset("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")

_WORKING_MARKERS = ("esc to interrupt",)

_APPROVAL_MARKERS = (
    "would you like to run the following",
    "would you like to grant these permissions",
    "would you like to make the following edits",
    "yes, just this once",
    "no, and tell codex what to do differently",
    "press enter to confirm or esc to cancel",
    "enter to submit answer",
    "mcp server to run tool",
    "run the tool and continue",
)

_ACTION_REQUIRED = "Action Required"

_TRUST_MARKER = "Do you trust the contents of this directory?"


def _approval_shown(body: str, title: str) -> bool:
    return any(m in " ".join(body.lower().split()) for m in _APPROVAL_MARKERS) or _ACTION_REQUIRED in title


def _trust_shown(body: str, title: str) -> bool:
    return _TRUST_MARKER in body


CODEX_DIALOG_TESTS: Tuple[Tuple[str, str, Callable[[str, str], bool]], ...] = (
    (SCREEN_CODEX_APPROVAL, FEED_LIGHT, _approval_shown),
    (SCREEN_CODEX_TRUST, FEED_STARTUP_GATE, _trust_shown),
)

CODEX_STATE_SCREENS: Tuple[Tuple[str, str], ...] = ((SCREEN_CODEX_RESTING_PROMPT, FEED_LIGHT),)

for _screen, _feed in (*((sid, feed) for sid, feed, _ in CODEX_DIALOG_TESTS), *CODEX_STATE_SCREENS):
    register_screen(_screen, family=FAMILY_CODEX, reader=READER_CODEX_PANE, feed=_feed)


def _strip_braille(line: str) -> str:
    return "".join(
        ch for ch in line if not (_BRAILLE_LO <= ord(ch) <= _BRAILLE_HI)
    )


def _has_elapsed_timer(text: str) -> bool:
    i = text.find("(")
    while i != -1:
        j = i + 1
        while j < len(text) and text[j].isdigit():
            j += 1
        if j > i + 1 and j < len(text) and text[j] == "s":
            return True
        i = text.find("(", i + 1)
    return False


def classify_codex_pane(text: str, pane_title: str = "") -> CodexPaneFacts:
    body = text or ""
    title = pane_title or ""
    if not body.strip() and not title.strip():
        return CodexPaneFacts(detail="codex pane capture was blank")

    working = (
        any(g in title for g in _SPINNER_GLYPHS)
        or any(m in body for m in _WORKING_MARKERS)
        or _has_elapsed_timer(body)
    )

    shown = {screen: test(body, title) for screen, _feed, test in CODEX_DIALOG_TESTS}
    trust, approval = shown[SCREEN_CODEX_TRUST], shown[SCREEN_CODEX_APPROVAL]

    core_present = any(
        RESTING_CORE in _strip_braille(line) for line in body.splitlines()
    )
    resting = core_present and not working and not approval and not trust

    return CodexPaneFacts(
        approval_dialog=approval,
        trust_dialog=trust,
        resting_prompt=resting,
        working_marker=working,
        detail="codex pane read: %s"
        % (
            "approval dialog"
            if approval
            else "trust dialog"
            if trust
            else "working"
            if working
            else "resting prompt"
            if resting
            else "no marker"
        ),
    )
