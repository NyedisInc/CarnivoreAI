
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

from src.core.timeline.bodies import blocks_of
from src.core.timeline.moves import MOVES_ALL, MOVES_OTHERS, record_move_kind

MAX_FORWARD_BYTES: int = 64 * 1024 * 1024
MAX_BACKWARD_BYTES: int = 8 * 1024 * 1024
MAX_RESULT_LINE_BYTES: int = 16 * 1024 * 1024
_OVERSIZE_PEEK: int = 64 * 1024
_DRAIN_CHUNK: int = 1 << 20
ENDED_AT_EOF, ENDED_AT_LIMIT, ENDED_MOVED_ON = "eof", "limit", "moved_on"
_USER_LINE, _ASSISTANT_LINE, _SIDECHAIN, _RESULT_BLOCK = b'"type":"user"', b'"type":"assistant"', b'"isSidechain":true', b'"tool_result"'
_TURN_END_LINE = b'"subtype":"turn_duration"'
_RESULT_ID = re.compile(rb'"tool_use_id"\s*:\s*"([^"\\]{1,200})"')


@dataclass(frozen=True)
class Half:

    record: Optional[Dict[str, Any]]
    block: Optional[Dict[str, Any]]
    size: int
    end: int


def _match(record: Any, block_type: str, key: str, call_id: str) -> Optional[Dict[str, Any]]:
    if not isinstance(record, dict):
        return None
    return next((b for b in blocks_of(record) if b.get("type") == block_type and b.get(key) == call_id), None)


def _parse(line: bytes) -> Any:
    try:
        return json.loads(line)
    except ValueError:
        return None


def _drain(handle: Any) -> int:
    skipped = 0
    while True:
        chunk = handle.readline(_DRAIN_CHUNK)
        skipped += len(chunk)
        if not chunk or chunk.endswith(b"\n"):
            return skipped


def move_kind(line: bytes, check_assistant: bool, skip_sidechain: bool = True) -> Optional[str]:
    candidate = (_USER_LINE in line and _RESULT_BLOCK not in line) or _TURN_END_LINE in line or (check_assistant and _ASSISTANT_LINE in line)
    if not candidate or (skip_sidechain and _SIDECHAIN in line):
        return None
    return record_move_kind(_parse(line), check_assistant)


@dataclass(frozen=True)
class Want:

    call_id: str
    start: int
    message_id: Optional[str] = None


class _Open:

    __slots__ = ("want", "limit", "moved", "owner")

    def __init__(self, want: Want, size: int) -> None:
        self.want, self.limit, self.moved = want, min(size, want.start + MAX_FORWARD_BYTES), False
        self.owner = want.message_id.encode() if want.message_id else None

    def verdict(self, size: int, pos: int) -> str:
        if self.limit < size and pos >= self.limit:
            return ENDED_AT_LIMIT
        return ENDED_MOVED_ON if self.moved else ENDED_AT_EOF


def _settle_moves(open_calls: Dict[str, _Open], line: bytes, main_file: bool) -> None:
    fresh = [o for o in open_calls.values() if not o.moved]
    if not fresh:
        return
    foreign = {o.owner for o in fresh if o.owner is not None and o.owner not in line}
    kind = move_kind(line, bool(foreign), main_file)
    for o in fresh:
        o.moved = kind == MOVES_ALL or (kind == MOVES_OTHERS and o.owner in foreign)


def _answer_ids(line: bytes) -> "list[str]":
    return [m.decode("utf-8", "replace") for m in _RESULT_ID.findall(line)] if _RESULT_BLOCK in line else []


def forward_results(real: str, wants: "list[Want]", size: int, main_file: bool = True) -> Dict[str, "tuple[Optional[Half], str]"]:
    queue = sorted({w.call_id: w for w in wants}.values(), key=lambda w: w.start)
    found: Dict[str, "tuple[Optional[Half], str]"] = {}
    open_calls: Dict[str, _Open] = {}
    nxt, pos = 0, 0
    with open(real, "rb") as handle:
        while nxt < len(queue) or open_calls:
            if not open_calls:
                pos = max(pos, queue[nxt].start)
                handle.seek(pos)
            while nxt < len(queue) and queue[nxt].start <= pos:
                open_calls[queue[nxt].call_id] = _Open(queue[nxt], size)
                nxt += 1
            for call_id in [c for c, o in open_calls.items() if pos >= o.limit]:
                found[call_id] = (None, open_calls.pop(call_id).verdict(size, pos))
            if not open_calls:
                continue
            line = handle.readline(MAX_RESULT_LINE_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_RESULT_LINE_BYTES and not line.endswith(b"\n"):
                peek = line[:_OVERSIZE_PEEK]
                total = len(line) + _drain(handle)
                pos += total
                for call_id in (i for i in _answer_ids(peek) if i in open_calls):
                    open_calls.pop(call_id)
                    found[call_id] = (Half(None, None, total, pos), ENDED_AT_EOF)
                continue
            if not line.endswith(b"\n"):
                break
            pos += len(line)
            _answer(open_calls, found, line, pos)
            _settle_moves(open_calls, line, main_file)
    for call_id, o in open_calls.items():
        found[call_id] = (None, o.verdict(size, pos))
    return found


def _answer(open_calls: Dict[str, _Open], found: Dict[str, "tuple[Optional[Half], str]"], line: bytes, pos: int) -> None:
    mine = [i for i in _answer_ids(line) if i in open_calls]
    if not mine:
        return
    record = _parse(line)
    for call_id in mine:
        block = _match(record, "tool_result", "tool_use_id", call_id)
        if block is not None:
            open_calls.pop(call_id)
            found[call_id] = (Half(record, block, len(line) - 1, pos), ENDED_AT_EOF)


def forward_result(real: str, call_id: str, start: int, size: int, message_id: Optional[str] = None,
                   main_file: bool = True) -> "tuple[Optional[Half], str]":
    return forward_results(real, [Want(call_id, start, message_id)], size, main_file)[call_id]


def backward_call(real: str, line_start: int, call_id: str) -> Optional[Half]:
    low = max(0, line_start - MAX_BACKWARD_BYTES)
    with open(real, "rb") as handle:
        handle.seek(low)
        window = handle.read(line_start - low)
    needle, hit = call_id.encode(), len(window)
    while True:
        hit = window.rfind(needle, 0, hit)
        if hit < 0:
            return None
        start = window.rfind(b"\n", 0, hit) + 1
        if start == 0 and low > 0:
            return None
        end = window.find(b"\n", hit)
        line = window[start:end if end >= 0 else len(window)]
        block = _match(_parse(line), "tool_use", "id", call_id)
        if block is not None:
            return Half(_parse(line), block, len(line), low + start + len(line) + 1)
        hit = start
