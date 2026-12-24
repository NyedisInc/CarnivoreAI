
from __future__ import annotations

import re
from typing import List, Optional, Pattern, Tuple

from src.core.attention.key_hints import hint_regex

FOOTER: Pattern[str] = hint_regex(r"^\s*Enter to confirm\s*[·•|,.-]\s*Esc to [a-z][a-z ]*$")
RULE: Pattern[str] = re.compile(r"^\s*[─━╌▔-]{10,}\s*$")
CLOSING_RULE: Pattern[str] = re.compile(r"^\s*─+(?: [^─]+ ─)?\s*$")
_COPY_START: Pattern[str] = re.compile(r"^\s*(?:❯\s*)?Copy to(?:\s|$)")
_COPY_DONE: Pattern[str] = re.compile(r" and continue\s*$")
_GLYPH: Pattern[str] = re.compile(r"^\s*[❯›>]\s")


def footer_index(lines: List[str]) -> Optional[int]:
    return next((i for i in range(len(lines) - 1, -1, -1) if FOOTER.match(lines[i])), None)


def is_live_bottom_dialog(lines: List[str], top: int, foot: int) -> bool:
    at = top - 1
    while at >= 0 and not lines[at].strip():
        at -= 1
    if at < 0 or not RULE.match(lines[at]):
        return False
    return is_lowest_on_screen(lines, foot)


def is_lowest_on_screen(lines: List[str], foot: int) -> bool:
    end = foot + 1
    while end < len(lines) and lines[end].strip() and FOOTER.match(" ".join(ln.strip() for ln in lines[foot:end + 1])):
        end += 1
    below = [ln for ln in lines[end:] if ln.strip()]
    return len(below) == 0 or (len(below) == 1 and CLOSING_RULE.match(below[0]) is not None)


def _paragraph_top(lines: List[str], at: int) -> int:
    top = at
    while top > 0 and lines[top - 1].strip() and not RULE.match(lines[top - 1]):
        top -= 1
    return top


def live_at_offset(text: str, offset: int) -> bool:
    lines = text.split("\n")
    foot = footer_index(lines)
    title = text.count("\n", 0, offset)
    return foot is not None and foot > title and is_live_bottom_dialog(lines, _paragraph_top(lines, title), foot)


def join_wrapped_copy_row(lines: List[str], foot: int) -> Tuple[List[str], int]:
    end = foot
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    start = end
    while start > 0 and lines[start - 1].strip():
        start -= 1
    out: List[str] = list(lines[:start])
    joining = False
    for line in lines[start:end]:
        if joining and not _GLYPH.match(line):
            out[-1] = out[-1].rstrip() + " " + line.strip()
        else:
            out.append(line)
        joining = bool(_COPY_START.match(out[-1])) and _COPY_DONE.search(out[-1]) is None
    out += lines[end:foot]
    return out + lines[foot:], len(out)
