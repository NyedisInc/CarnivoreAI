
from __future__ import annotations

import re
from typing import List, Pattern, Sequence

from src.core.attention.key_hints import hint_regex

ASK_HINT_LINE: Pattern[str] = hint_regex(
    r"^\s*(?:(?:Tab/Arrow keys|↑/↓|←/→) to (?:navigate|switch)|enter to (?:select|confirm|submit)"
    r"|space to toggle)\b")
ASK_TITLE_LINE: Pattern[str] = re.compile(r"^\s*(?:Ask(?: · |\s{2,})\S|←\s.*[☐☒✔].*→\s*$)")
FREE_TEXT_ROW: Pattern[str] = hint_regex(r"^\s*(?:[❯›>]\s*)?\d+\.\s+(?:\[[^\]]?\]\s+)?Type something")


def shows_ask_screen(lines: Sequence[str], top: int, last_row: int, foot: int) -> bool:
    above: List[str] = list(lines[top:last_row + 1])
    tail: List[str] = list(lines[last_row + 1:foot + 1])
    return (any(FREE_TEXT_ROW.match(ln) for ln in above)
            or any(ASK_TITLE_LINE.match(ln) for ln in above)
            or any(ASK_HINT_LINE.match(ln) for ln in tail))
