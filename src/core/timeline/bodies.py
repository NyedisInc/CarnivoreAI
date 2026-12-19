
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

from src.core.timeline import cursor as cursors
from src.core.timeline import prompts
from src.core.timeline.context import ExtractContext
from src.core.timeline.extract import MAX_LINE_BYTES, extract_line
from src.core.timeline.model import FAMILY_CLAUDE, SERIAL_HASH_PREFIX, SERIAL_ID_CHARS, Kind, TimelineEvent
from src.core.timeline.text_safe import encodable
from src.core.transcript_manifest.tail import line_serial

MAX_BODY_CHARS: int = 64 * 1024
OVERSIZE_MARGIN_CHARS: int = 16 * 1024
_BYTES_PER_CHAR: int = 4
_WINDOW_GROWTH: int = 4
MAX_WINDOW_BYTES: int = 32 * 1024 * 1024
TOO_DEEP_TEXT: str = "[too deeply nested to show]"
MAX_JSON_DEPTH: int = 500
_ID_RE = re.compile(r"\A([^\s:]{1,120}):([^\s:]{1,120}):(\d{1,15}):(\d{1,4}):([^\s:]{1,16})\Z")


class EventIdError(ValueError):
    pass


class StaleEvent(LookupError):
    pass


@dataclass(frozen=True)
class EventId:

    conv: str
    file_key: str
    offset: int
    n: int
    serial8: str


def parse_event_id(text: str) -> EventId:
    found = _ID_RE.match(text)
    if found is None:
        raise EventIdError("an event id is <conv>:<file_key>:<offset>:<n>:<serial8>")
    return EventId(found.group(1), found.group(2), int(found.group(3)), int(found.group(4)), found.group(5))


def blocks_of(record: Dict[str, Any]) -> list:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _exceeds_depth(value: Any, limit: int = MAX_JSON_DEPTH) -> bool:
    if not isinstance(value, (dict, list)):
        return False
    stack: list = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > limit:
            return True
        children = node.values() if isinstance(node, dict) else node
        for child in children:
            if isinstance(child, (dict, list)):
                stack.append((child, depth + 1))
    return False


def json_text(value: Any, ensure_ascii: bool = True) -> str:
    if _exceeds_depth(value):
        return TOO_DEEP_TEXT
    try:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=ensure_ascii)
    except RecursionError:
        return TOO_DEEP_TEXT


def flatten(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(item.get("text", "") for item in value if isinstance(item, dict) and isinstance(item.get("text"), str))
    return json_text(value) if value is not None else ""


def _kind_text(event: TimelineEvent, record: Dict[str, Any]) -> Optional[str]:
    from src.core.attention.transcript_records import record_text  # noqa: PLC0415

    kind, call_id = event.kind, event.data.get("tool_use_id")
    if kind in (Kind.PROMPT, Kind.COMMAND, Kind.REPLY):
        attachment = record.get("attachment")
        if record.get("type") == "attachment" and isinstance(attachment, dict):
            return prompts.text_of(attachment.get("prompt"))
        return record_text(record)
    if kind is Kind.QUEUE:
        content = record.get("content")
        return content if isinstance(content, str) else record_text(record)
    blocks = blocks_of(record)
    if kind is Kind.TOOL_CALL:
        call = next((b for b in blocks if b.get("type") == "tool_use" and b.get("id") == call_id), None)
        return json_text(call.get("input")) if call else None
    if kind is Kind.TOOL_RESULT:
        result = next((b for b in blocks if b.get("type") == "tool_result" and b.get("tool_use_id") == call_id), None)
        return flatten(result.get("content")) if result else None
    return None


def _clean(text: str) -> tuple:
    from src.core.cross_session_search import strip_ansi  # noqa: PLC0415
    from src.core.stream_redactor import redact_whole  # noqa: PLC0415

    redacted = redact_whole(encodable(strip_ansi(text)))
    return redacted[:MAX_BODY_CHARS], len(redacted) > MAX_BODY_CHARS


def clean_window(prefix_of: Callable[[int], str], total: int, cap: int, per_char: int, context: str = "") -> Tuple[str, str, bool]:
    from src.core.cross_session_search import strip_ansi  # noqa: PLC0415
    from src.core.stream_redactor import redact_whole  # noqa: PLC0415

    context = encodable(strip_ansi(context))
    need = cap + OVERSIZE_MARGIN_CHARS
    limit = min(total, MAX_WINDOW_BYTES)
    window = min(limit, need * per_char)
    while True:
        stripped = encodable(strip_ansi(prefix_of(window)))
        if len(stripped) >= need or window >= limit:
            break
        window = min(limit, window * _WINDOW_GROWTH)
    trimmed = len(stripped) > need
    redacted = redact_whole(context + stripped[:need])
    head, redacted = redacted[:len(context)], redacted[len(context):]
    if window >= total and not trimmed:
        return head, redacted[:cap], len(redacted) > cap
    return head, redacted[:max(0, min(cap, len(redacted) - OVERSIZE_MARGIN_CHARS))], True


def clean_prefix(body_bytes: bytes) -> tuple:
    _head, text, cut = clean_window(lambda n: body_bytes[:n].decode("utf-8", "ignore"), len(body_bytes), MAX_BODY_CHARS, _BYTES_PER_CHAR)
    return text, cut


def read_line(real: str, ident: EventId) -> bytes:
    start = cursors.line_start_before(real, ident.offset)
    if start is None:
        raise StaleEvent("no line ends at that offset any more")
    with open(real, "rb") as handle:
        handle.seek(start)
        raw = handle.read(ident.offset - start)
    if len(raw) != ident.offset - start:
        raise StaleEvent("the file is shorter than the id says")
    body_bytes = raw[:-1]
    serial = line_serial(body_bytes)
    if serial.removeprefix(SERIAL_HASH_PREFIX)[:SERIAL_ID_CHARS] != ident.serial8:
        raise StaleEvent("the line at that offset is not the one the id names")
    return body_bytes


def read_body(real: str, ident: EventId, family: str = FAMILY_CLAUDE) -> Dict[str, Any]:
    body_bytes = read_line(real, ident)
    serial = line_serial(body_bytes)
    events = extract_line(ExtractContext(conv=ident.conv, file_key=ident.file_key, family=family), body_bytes, ident.offset, serial=serial)
    if ident.n >= len(events):
        raise StaleEvent("that line does not make that many events")
    event = events[ident.n]
    base = {"event": event, "bytes": len(body_bytes), "withheld": None}
    if event.kind is Kind.THINKING:
        return {**base, "body": None, "truncated": False, "withheld": "thinking"}
    if len(body_bytes) > MAX_LINE_BYTES:
        text, cut = clean_prefix(body_bytes)
        return {**base, "body": text, "truncated": cut}
    try:
        record = json.loads(body_bytes)
    except (ValueError, RecursionError):
        record = None
    text = _kind_text(event, record) if isinstance(record, dict) else None
    text, cut = _clean(text if text is not None else body_bytes.decode("utf-8", "replace"))
    return {**base, "body": text, "truncated": cut}
