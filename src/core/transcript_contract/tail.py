
from __future__ import annotations

from typing import Any, Iterable, List, Mapping, Tuple

from pydantic_core import from_json

from src.core.transcript_contract.claude_parse import parse_claude_obj
from src.core.transcript_contract.parsed import ParsedLine

_NEWLINE = b"\n"


def decode_tail_record(line: bytes | str) -> dict | None:
    try:
        obj = from_json(line, allow_inf_nan=False, cache_strings="keys")
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def decode_window(window: bytes, *, drop_first_line: bool = False) -> Tuple[dict, ...]:
    lines = window.split(_NEWLINE)
    if drop_first_line and lines:
        lines = lines[1:]
    objects: List[dict] = []
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        obj = decode_tail_record(raw)
        if obj is not None:
            objects.append(obj)
    return tuple(objects)


def typed_lines(records: Iterable[Mapping[str, Any]]) -> Tuple[ParsedLine, ...]:
    return tuple(parse_claude_obj(record) for record in records)
