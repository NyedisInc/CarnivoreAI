
from __future__ import annotations

import os
from typing import Optional

from src.core.timeline import cursor as cursors
from src.core.timeline import mapping, oversize, reading
from src.core.timeline.context import ExtractContext
from src.core.timeline.model import FAMILY_CLAUDE, Family

WINDOW_BYTES: int = 256 * 1024
FOLD_BACK_BYTES: int = WINDOW_BYTES // 4
MAX_SCAN_BYTES: int = 16 * WINDOW_BYTES


class BeforeCursorError(ValueError):
    pass


def _is_hidden(real: str, begin: int, end: int) -> bool:
    with open(real, "rb") as handle:
        handle.seek(begin)
        head = handle.read(min(oversize.STUB_HEAD_BYTES, end - begin)).decode("utf-8", "replace")
    return mapping.classify(oversize.head_census_key(oversize.scan_head(head))) == mapping.IGNORED_CLASS


def _window_start(real: str, end: int) -> int:
    position, shown, floor = end, 0, max(0, end - MAX_SCAN_BYTES)
    while position > 0 and shown < WINDOW_BYTES:
        begin = cursors.line_start_before(real, position)
        if begin is None:
            return position if position < end else 0
        if not _is_hidden(real, begin, position):
            shown += position - begin
        position = begin
        if position <= floor:
            break
    return 0 if position <= FOLD_BACK_BYTES else position


def _older_cursor(real: str, conv: str, file_key: str, start: int, family: Family) -> Optional[cursors.Cursor]:
    if start == 0:
        return None
    begin = cursors.line_start_before(real, start)
    if begin is None:
        return None
    line = reading.read_from(real, conv, file_key, family, begin, None, size=start, limit=1,
                             ctx=ExtractContext(conv=conv, file_key=file_key, family=family), max_bytes=max(1, start - begin), remember=False)
    return cursors.Cursor(conv, file_key, start, line.last_serial or "")


def newest(real: str, conv: str, file_key: str, before: Optional[cursors.Cursor] = None, family: Family = FAMILY_CLAUDE) -> dict:
    size = os.stat(real).st_size
    if before is not None:
        reset = cursors.check(real, before, size=size)
        if reset is not None:
            raise BeforeCursorError("that cursor is no longer a line end of this file")
        end = before.offset
    else:
        end = size
    start = _window_start(real, end)
    page = reading.read_window(real, conv, file_key, family, start, end)
    nxt = cursors.Cursor(conv, file_key, page.end, page.last_serial or "").wire() if page.end > 0 else None
    older = _older_cursor(real, conv, file_key, start, family)
    return {"events": page.events, "next": nxt, "end": before is None, "reset": None, "next_before": None, "indexing": None, "size": size,
            "chips": [], "older": older.wire() if older else None}
