
from __future__ import annotations

import re
from typing import List, Optional, Pattern, Tuple

from src.core.approvals.bounds import clip_body
from src.core.approvals.extract import (
    BODY_MAX_BYTES, FAMILY_CODEX, KIND_OTHER, ROLE_OPTION, Dialog, Row, fingerprint_for, squash)
from src.core.screens.catalog import FAMILY_CODEX, FEED_INBOX, READER_DIALOG_EXTRACT, register as register_screen
from src.core.session_startup_gate import SCREEN_CODEX_UPDATE
from src.core.timers.redact import redact

register_screen(SCREEN_CODEX_UPDATE, family=FAMILY_CODEX, reader=READER_DIALOG_EXTRACT, feed=FEED_INBOX)

SKIP_LABEL: str = "Skip"
UPDATE_NOW_PREFIX: str = "Update now (runs `"
SKIP_UNTIL_LABEL: str = "Skip until next version"

HEADING: Pattern[str] = re.compile(r"^\s*Update available\s*[·•]\s*(\S+)\s*(?:→|->)\s*(\S+)\s*$")
_ROW: Pattern[str] = re.compile(r"^(\s*)([›❯>])?\s*(\d+)\.\s+(\S.*?)\s*$")
_UPDATE_ROW: Pattern[str] = re.compile(r"^Update now \(runs `[^`]+`\)$")
_FOOTER: Pattern[str] = re.compile(r"^\s*enter\s+continue\s*·\s*esc\s+skip\s*$", re.I)
_FOOTER_WRAP_LINES: int = 2
_HEADING_SCAN_LINES: int = 8
_SHAPES: Tuple[Tuple[str, ...], ...] = ((SKIP_LABEL,), (SKIP_LABEL, SKIP_UNTIL_LABEL))


def _footer_index(lines: List[str]) -> Optional[int]:
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    for span in range(1, _FOOTER_WRAP_LINES + 1):
        at = end - span
        if at >= 0 and _FOOTER.match(" ".join(ln.strip() for ln in lines[at:end])):
            return at
    return None


def _row_block(lines: List[str], foot: int) -> Optional[Tuple[int, List[str], int]]:
    end = foot
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    start = end
    while start > 0 and _ROW.match(lines[start - 1]):
        start -= 1
    found = [_ROW.match(ln) for ln in lines[start:end]]
    if not found or any(m is None for m in found):
        return None
    cursors = [i for i, m in enumerate(found) if m.group(2)]  # type: ignore[union-attr]
    numbers = [m.group(3) for m in found]  # type: ignore[union-attr]
    columns = {m.start(3) for m in found}  # type: ignore[union-attr]
    if len(cursors) != 1 or numbers != [str(i + 1) for i in range(len(found))] or len(columns) != 1:
        return None
    return start, [m.group(4) for m in found], cursors[0]  # type: ignore[union-attr]


def is_known_shape(labels: List[str]) -> bool:
    return bool(labels) and _UPDATE_ROW.match(labels[0]) is not None and tuple(labels[1:]) in _SHAPES


def decode(text: str) -> Optional[Dialog]:
    lines = (text or "").splitlines()
    foot = _footer_index(lines)
    block = _row_block(lines, foot) if foot is not None else None
    if block is None:
        return None
    start, labels, cursor = block
    if not is_known_shape(labels):
        return None
    heading = next((m for m in (HEADING.match(ln) for ln in reversed(lines[max(0, start - _HEADING_SCAN_LINES):start])) if m), None)
    if heading is None:
        return None
    question = f"Update available · {heading.group(1)} → {heading.group(2)}"
    body_lines = [ln.rstrip() for ln in lines[max(0, start - _HEADING_SCAN_LINES):foot] if ln.strip()]
    body = clip_body(redact("\n".join(body_lines)), BODY_MAX_BYTES)
    keys = [squash(label) for label in labels]
    return Dialog(
        family=FAMILY_CODEX, kind=KIND_OTHER, question=redact(question), body=body,
        rows=tuple(Row(label, ROLE_OPTION, None, key) for label, key in zip(labels, keys)), cursor=cursor, multi_select=False,
        fingerprint=fingerprint_for(FAMILY_CODEX, KIND_OTHER, squash(question), keys),
        startup_kind=SCREEN_CODEX_UPDATE)
