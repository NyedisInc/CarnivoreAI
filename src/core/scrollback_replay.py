
from __future__ import annotations

import re
from typing import Optional, Tuple

_BARE_LF = re.compile(rb"(?<!\r)\n")


def normalize_replay_newlines(data: bytes) -> bytes:
    if not data:
        return data
    return _BARE_LF.sub(b"\r\n", data)


def strip_trailing_newline(data: bytes) -> bytes:
    if data.endswith(b"\r\n"):
        return data[:-2]
    if data.endswith(b"\n"):
        return data[:-1]
    return data


def restore_scrollback_cursor(
    data: bytes, cursor: Optional[Tuple[int, int]]
) -> bytes:
    if not data or cursor is None:
        return data
    return with_cursor_restore(strip_trailing_newline(data), cursor)


def with_cursor_restore(
    data: bytes, cursor: Optional[Tuple[int, int]]
) -> bytes:
    if not data or cursor is None:
        return data
    col, row = cursor
    return data + f"\x1b[{row + 1};{col + 1}H".encode("ascii")


_CURSOR_KEYS_MODE = (b"\x1b[?1h", b"\x1b[?1l")
_KEYPAD_MODE = (b"\x1b=", b"\x1b>")


def mode_flag(text: Optional[str]) -> Optional[bool]:
    return {"1": True, "0": False}.get(text or "")


def with_input_modes(data: bytes, cursor_keys: Optional[bool], keypad: Optional[bool]) -> bytes:
    if not data:
        return data
    for flag, (on, off) in ((cursor_keys, _CURSOR_KEYS_MODE), (keypad, _KEYPAD_MODE)):
        if flag is not None:
            data += on if flag else off
    return data
