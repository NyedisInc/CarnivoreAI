
from __future__ import annotations

import re
from typing import List, Optional

from src.core.attention.pane_prompt_box import is_rule_line
from src.core.session_delivery import input_box

MENU_NONE: str = "no_menu"
MENU_CONTINUE: str = "continue"
MENU_QR: str = "show_qr"
MENU_DISCONNECT: str = "disconnect"
MENU_OTHER: str = "other"

_TITLE: str = "remote control"
_FOOTER: str = "esc to close"
_ROW_DISCONNECT: str = "disconnect this session"
_ROW_QR: str = "show qr code"
_ROW_CONTINUE: str = "continue"
_MARKER: str = "❯"
_EDGE = re.compile(r"^[^\w/]+|[^\w.]+$")


def _lines(capture: Optional[str]) -> List[str]:
    if not capture:
        return []
    return [input_box.strip_escapes(raw).strip().lower() for raw in capture.split("\n")]


def _row_text(line: str) -> str:
    return line.lstrip(_MARKER + "  │|").strip()


def classify_menu(capture: Optional[str]) -> str:
    rows = _lines(capture)
    titles = [i for i, row in enumerate(rows) if _EDGE.sub("", row) == _TITLE]
    if not titles or not any(_FOOTER in row for row in rows[titles[-1]:]):
        return MENU_NONE
    if any(is_rule_line(row) for row in rows[titles[-1]:]):
        return MENU_NONE
    body = rows[titles[-1] + 1:]
    texts = [_row_text(row) for row in body]
    has_rows = (any(t.startswith(_ROW_DISCONNECT) for t in texts) and any(t.startswith(_ROW_QR) for t in texts)
                and any(t == _ROW_CONTINUE for t in texts))
    selected = [_row_text(row) for row in body if row.lstrip("  │|").startswith(_MARKER)]
    if not has_rows or len(selected) != 1:
        return MENU_OTHER
    if selected[0].startswith(_ROW_DISCONNECT):
        return MENU_DISCONNECT
    if selected[0].startswith(_ROW_QR):
        return MENU_QR
    return MENU_CONTINUE if selected[0] == _ROW_CONTINUE else MENU_OTHER


def dialog_on_screen(capture: Optional[str]) -> bool:
    return classify_menu(capture) != MENU_NONE
