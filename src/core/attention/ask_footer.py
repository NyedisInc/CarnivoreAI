
from __future__ import annotations

import re
from typing import List, Optional, Pattern, Sequence, Tuple

_HINT_SEGMENT: Pattern[str] = re.compile(
    r"(?:↑/↓|tab/arrow keys) to navigate|←/→ to switch|enter to (?:select|confirm|submit)|space to toggle|ctrl\+g to edit in vim"
    r"|n to add notes|tab to switch questions")
_ACTION_SEGMENT: Pattern[str] = re.compile(r"enter to (?:select|confirm|submit)|space to toggle")
_PREVIEW_HINT: Pattern[str] = re.compile(r"n to add notes|tab to switch questions")
_PREVIEW_ROW_LINES: int = 40
_CONFIRM: str = "enter to confirm"
_END: str = "esc to cancel"
_SEPARATORS: Pattern[str] = re.compile(r"\s*[·•|,]\s*|\s+-\s+")
FOOTER_WRAP_LINES: int = 3

_RULE: Pattern[str] = re.compile(r"^\s*[─━╌╍┄┅┈┉▔-]{10,}\s*$")
_NUMBERED: Pattern[str] = re.compile(r"^\s*[❯›>]?\s*\d+\.\s+\S")
_DESCRIPTION: Pattern[str] = re.compile(r"^ {3,}\S")
_CURSOR_ROW: Pattern[str] = re.compile(r"^\s*[❯›>]\s+\S")
_FREE_TEXT: Pattern[str] = re.compile(r"^\s*[❯›>]?\s*\d+\.\s+(?:\[[^\]]?\]\s+)?Type something", re.I)
_ASK_TITLE: Pattern[str] = re.compile(r"^\s*Ask(?: · |\s{2,})\S")


def footer_segments(text: str) -> Optional[Tuple[str, ...]]:
    parts: List[str] = [p.strip().lower() for p in _SEPARATORS.split(text.strip()) if p.strip()]
    if len(parts) < 2 or parts[-1] != _END:
        return None
    hints = tuple(parts[:-1])
    if not all(_HINT_SEGMENT.fullmatch(h) for h in hints) or not any(_ACTION_SEGMENT.fullmatch(h) for h in hints):
        return None
    return hints


def _rows_directly_above(lines: Sequence[str], start: int) -> Optional[List[str]]:
    span: List[str] = []
    found_row = False
    judged = False
    for i in range(start - 1, -1, -1):
        line = lines[i]
        if _RULE.match(line):
            break
        span.append(line)
        if not line.strip() or judged:
            continue
        if _NUMBERED.match(line):
            found_row = judged = True
        elif _DESCRIPTION.match(line) or _CURSOR_ROW.match(line):
            continue
        else:
            return None
    return span if found_row else None


def is_ask_footer(lines: Sequence[str], start: int, span: int) -> bool:
    chunk = lines[start:start + span]
    if len(chunk) < span or not all(ln.strip() for ln in chunk):
        return False
    hints = footer_segments(" ".join(ln.strip() for ln in chunk))
    if hints is None:
        return False
    if any(_PREVIEW_HINT.fullmatch(h) for h in hints):
        return any(_NUMBERED.match(ln) for ln in lines[max(0, start - _PREVIEW_ROW_LINES):start])
    above = _rows_directly_above(lines, start)
    if above is None:
        return False
    if _CONFIRM in hints:
        return any(_FREE_TEXT.match(ln) or _ASK_TITLE.match(ln) for ln in above)
    return True


def ask_footer_start(lines: Sequence[str]) -> Optional[Tuple[int, int]]:
    best: Optional[Tuple[int, int]] = None
    covered = 0
    for i in range(len(lines)):
        if i < covered:
            continue
        for span in range(1, FOOTER_WRAP_LINES + 1):
            if is_ask_footer(lines, i, span):
                best, covered = (i, span), i + span
                break
    return best
