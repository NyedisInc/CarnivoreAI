
from __future__ import annotations

import re
from typing import List, Optional, Pattern, Tuple

from src.core.approvals.bounds import clip_body
from src.core.approvals.extract import (
    BODY_MAX_BYTES, FAMILY_CLAUDE, KIND_OTHER, ROLE_OPTION, Dialog, Row, fingerprint_for, normalize_body, squash)
from src.core.screens.catalog import FAMILY_CLAUDE, FEED_INBOX, READER_DIALOG_EXTRACT, register as register_screen
from src.core.session_startup_gate import SCREEN_HELD_PEER_MESSAGE
from src.core.timers.redact import redact

register_screen(SCREEN_HELD_PEER_MESSAGE, family=FAMILY_CLAUDE, reader=READER_DIALOG_EXTRACT, feed=FEED_INBOX)

_CURSOR: Pattern[str] = re.compile(r"^\s*([❯›>])?\s*")
DENY_ROW: Pattern[str] = re.compile(r"^\s*(?:[❯›>]\s*)?Deny\s*[—–-]\s*drop\b")
DELIVER_ROW: Pattern[str] = re.compile(r"^\s*(?:[❯›>]\s*)?Deliver\s+this\s+message\b")
_NUMBERED_ROW: Pattern[str] = re.compile(r"^\s*(?:[❯›>]\s*)?\d+\.\s")
DELIVER_LABEL: str = "deliverthismessagetoclaude"
BOTTOM_LINES: int = 8
FOOTER_LINES: int = 3
BODY_LINES: int = 14
QUESTION: str = "a message from another session was held"


def bottom_rows(lines: List[str]) -> Optional[Tuple[int, int, int]]:
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    shown = [i for i in range(end) if lines[i].strip()][-BOTTOM_LINES:]
    deliver = next((i for i in reversed(shown) if DELIVER_ROW.match(lines[i])), None)
    deny = next((i for i in reversed(shown) if deliver is not None and i < deliver and DENY_ROW.match(lines[i])), None)
    if deliver is None or deny is None or any(_NUMBERED_ROW.match(lines[i]) for i in range(deny, end)):
        return None
    return deny, deliver, end


_ESC_BACK: Pattern[str] = re.compile(r"esc\s+to\s+go\s+back\s*$", re.IGNORECASE)
_NO_ROW: Pattern[str] = re.compile(r"^\s*(?:[❯›>]\s*)?No,\s+go\s+back\s*$")
_ALWAYS_MARKS: Tuple[str, ...] = ("alwaysdeliver", "makethewindowlargertochoose", "yes,inthissession")
ALWAYS_LINES: int = 16


def _shown(lines: List[str], count: int) -> List[int]:
    return [i for i, ln in enumerate(lines) if ln.strip()][-count:]


def clipped_held(lines: List[str]) -> bool:
    end = _shown(lines, 1)[-1] + 1 if any(ln.strip() for ln in lines) else 0
    for k in range(1, FOOTER_LINES + 1):
        start = end - k
        if start < 1:
            return False
        joined = squash(" ".join(lines[start:end])).lower()
        if not (joined.endswith("tocancel") and "alwaysdeliver" in joined):
            continue
        above = [i for i in range(max(0, start - 3), start) if lines[i].strip()]
        deny = next((i for i in reversed(above) if DENY_ROW.match(lines[i])), None)
        return deny is not None and not any(_NUMBERED_ROW.match(lines[i]) for i in range(deny, end))
    return False


def always_deliver_screen(lines: List[str]) -> bool:
    shown = _shown(lines, ALWAYS_LINES)
    tail = shown[-3:]
    if not any(_ESC_BACK.search(lines[i]) for i in tail) or not any(_NO_ROW.match(lines[i]) for i in shown):
        return False
    return any(mark in squash(" ".join(lines[i] for i in shown)).lower() for mark in _ALWAYS_MARKS)


def is_owner_screen(lines: List[str]) -> bool:
    return bottom_rows(lines) is not None or clipped_held(lines) or always_deliver_screen(lines)


def _row(lines: List[str]) -> Tuple[str, bool]:
    glyph = _CURSOR.match(lines[0]).group(1) is not None
    return " ".join([_CURSOR.sub("", lines[0], count=1).strip(), *(ln.strip() for ln in lines[1:])]).strip(), glyph


def _footer_start(lines: List[str], deliver: int, end: int) -> Optional[int]:
    for k in range(1, FOOTER_LINES + 1):
        start = end - k
        if start <= deliver:
            return None
        joined = squash(" ".join(lines[start:end])).lower()
        if joined.endswith("tocancel") and "alwaysdeliver" in joined:
            return start
    return None


def decode(lines: List[str]) -> Optional[Dialog]:
    found = bottom_rows(lines)
    if found is None:
        return None
    deny, deliver, end = found
    foot = _footer_start(lines, deliver, end)
    if foot is None:
        return None
    first, f_glyph = _row(lines[deny:deliver])
    second, s_glyph = _row([ln for ln in lines[deliver:foot] if ln.strip()])
    if f_glyph == s_glyph or squash(second).lower() != DELIVER_LABEL:
        return None
    rows = [Row(label, ROLE_OPTION, None, squash(label)) for label in (first, second)]
    above = [ln.rstrip() for ln in lines[max(0, deny - BODY_LINES):deny] if ln.strip()]
    body = clip_body(redact("\n".join(above + [first, second])), BODY_MAX_BYTES)
    return Dialog(
        family=FAMILY_CLAUDE, kind=KIND_OTHER, question=QUESTION, body=body, rows=tuple(rows), cursor=0 if f_glyph else 1,
        multi_select=False,
        fingerprint=fingerprint_for(FAMILY_CLAUDE, KIND_OTHER, squash(QUESTION), [r.key for r in rows], normalize_body(above)),
        startup_kind=SCREEN_HELD_PEER_MESSAGE)
