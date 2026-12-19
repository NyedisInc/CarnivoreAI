
from __future__ import annotations

import json
from typing import Any, Iterator, Mapping, Optional, Sequence, Tuple

from src.core.timeline.shadow_spans import SpanError, SpanReader

HOOK_END_SUBTYPES = ("turn_duration", "stop_hook_summary")
MAX_PIECES: int = 40
MAX_PROOF_BYTES: int = 16 * 1024 * 1024


def lines_of(spans: SpanReader, start: int, end: int) -> Iterator[Tuple[int, int, bytes]]:
    at = start
    for line in spans.line(start, end).splitlines(keepends=True):
        yield at, at + len(line), line
        at += len(line)


def _json(line: bytes) -> Optional[Mapping[str, Any]]:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def end_line_is_hook_end(spans: SpanReader, row: Mapping[str, Any]) -> bool:
    ended, start, last = row.get("ended_off"), row.get("turn_start"), row.get("turn_end_off")
    if ended is None or start is None or last is None:
        return False
    try:
        for _begin, end, line in lines_of(spans, start, max(last, ended)):
            if end == ended:
                record = _json(line)
                return bool(record and record.get("type") == "system" and record.get("subtype") in HOOK_END_SUBTYPES)
    except SpanError:
        return False
    return False


def span_shows_hook_end(spans: SpanReader, row: Mapping[str, Any]) -> bool:
    start, last = row.get("turn_start"), row.get("turn_end_off")
    if start is None or last is None or last - start > MAX_PROOF_BYTES:
        return True
    try:
        for _begin, _end, line in lines_of(spans, start, last):
            if b"turn_duration" in line or b"stop_hook_summary" in line:
                record = _json(line)
                if record and record.get("type") == "system" and record.get("subtype") in HOOK_END_SUBTYPES:
                    return True
    except SpanError:
        return True
    return False


def _ends_old_read(record: Mapping[str, Any], answer: Optional[str]) -> bool:
    from src.core.swarm import reply_turns  # noqa: PLC0415

    if answer is None:
        return reply_turns._interrupted(dict(record))  # noqa: SLF001
    message = record.get("message")
    return record.get("type") == "assistant" and not record.get("isSidechain") and isinstance(message, dict) and message.get("id") == answer


def _pieces(row: Mapping[str, Any], later: Sequence[Mapping[str, Any]], size: int) -> Sequence[Tuple[int, int]]:
    bounds = sorted({other["turn_start"] for other in later if other["turn_start"] > row["off"]})[:MAX_PIECES]
    out, start = [], row["off"]
    for end in [*bounds, size]:
        if end > start:
            out.append((start, end))
            start = end
    return out


def crossing_proved(spans: SpanReader, row: Mapping[str, Any], later: Sequence[Mapping[str, Any]], size: int, answer: Optional[str]) -> bool:
    from src.core.swarm import reply_turns  # noqa: PLC0415

    last = row.get("turn_end_off")
    if last is None:
        return False
    needle, seen_prompt, read = (answer or "").encode(), False, 0
    try:
        for begin, end in _pieces(row, later, size):
            read += end - begin
            if read > MAX_PROOF_BYTES:
                return False
            for start, stop, line in lines_of(spans, begin, end):
                if not (needle and needle in line) and not (b"user" in line or b"queued_command" in line):
                    continue
                record = _json(line)
                if record is None:
                    continue
                if _ends_old_read(record, answer):
                    return start >= last and seen_prompt
                if start >= last and reply_turns.prompt_text(dict(record)) is not None:
                    seen_prompt = True
    except SpanError:
        return False
    return False
