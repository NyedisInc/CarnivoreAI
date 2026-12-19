
from __future__ import annotations

import re
from typing import Pattern, Sequence

from src.core.attention.key_hints import hint_regex

PASTE_LINE: Pattern[str] = hint_regex(r"^\s*Paste\s+code\s+here\s+if\s+prompted\s*$")

BROWSER_LINE: Pattern[str] = hint_regex(r"^\s*Browser\s+didn't\s+open\?\s+Use\s+the\s+URL\s+below\s+to\s+sign\s+in")

PASTE_BOX: Pattern[str] = re.compile(r"^\s*>(?:\s.*)?$")

CODE_CONTINUATION: Pattern[str] = re.compile(r"^\s+[\w\-+/=.#%~:@]+\s*$")

MAX_CODE_ROWS: int = 6

CANCEL_FOOTER: Pattern[str] = hint_regex(r"^\s*esc\s+to\s+cancel\s*$")


def detect_login_code_screen(block: Sequence[str]) -> bool:
    lines = [line for line in block if line.strip()]
    paste_at = next((i for i in range(len(lines) - 1, -1, -1) if PASTE_LINE.match(lines[i])), None)
    if paste_at is None:
        return False
    below = lines[paste_at + 1:]
    footer = bool(below) and CANCEL_FOOTER.match(below[-1]) is not None
    code = below[:-1] if footer else below
    if not code or len(code) > MAX_CODE_ROWS or PASTE_BOX.match(code[0]) is None:
        return False
    if any(CODE_CONTINUATION.match(row) is None for row in code[1:]):
        return False
    return footer or any(BROWSER_LINE.match(line) for line in lines[:paste_at])
