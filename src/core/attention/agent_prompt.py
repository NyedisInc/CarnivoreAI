
from __future__ import annotations

import json
import os
import re
import threading
from typing import Any, Dict, Mapping, Optional, Tuple

from src.core.attention.transcript_records import (
    is_interrupt,
    is_local_command,
    is_real_user_prompt,
    is_task_notification,
    record_text,
)

TAIL_BYTES: int = 256 * 1024
MAX_LINE_BYTES: int = 4 * 1024 * 1024
_CACHE_MAX: int = 256

_CACHE_LOCK = threading.Lock()
_CACHE: Dict[Tuple[str, str], Tuple[int, int, Optional[bool]]] = {}

_CROSSTALK_HEADER_RE = re.compile(
    r"\Acrosstalk from @[^\n]* thread t-[\w-]+ msg m-[\w-]+(?:\n|\Z)"
)
_USER_REQUEST_OPEN_RE = re.compile(r"\A<USER_REQUEST>\s*")
_PASTED_OPEN_RE = re.compile(r"\A<pasted_content\b[^>]*>\s*")
_CLAUDE_PEER_PREFIX_RE = re.compile(r"\AAnother Claude session sent a message:\s*")
_CROSS_SESSION_OPEN_RE = re.compile(r"\A<cross-session-message\b[^>]*>\s*")


def is_agent_prompt_text(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    body = text.lstrip()
    for pattern in (
        _USER_REQUEST_OPEN_RE,
        _PASTED_OPEN_RE,
        _CLAUDE_PEER_PREFIX_RE,
        _CROSS_SESSION_OPEN_RE,
    ):
        updated = pattern.sub("", body, count=1)
        if updated != body:
            body = updated.lstrip()
    return _CROSSTALK_HEADER_RE.match(body) is not None


def _is_tool_result_only(record: Mapping[str, Any]) -> bool:
    message = record.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    if not isinstance(content, list) or not content:
        return False
    return all(isinstance(b, Mapping) and b.get("type") == "tool_result" for b in content)


def is_claude_peer_record(record: Mapping[str, Any]) -> bool:
    if record.get("type") != "user":
        return False
    if (
        record.get("isMeta") is True
        or record.get("isSidechain") is True
        or record.get("isCompactSummary") is True
        or record.get("toolUseResult") is not None
        or _is_tool_result_only(record)
    ):
        return False
    if record.get("turnOrigin") == "peer":
        return True
    origin = record.get("origin")
    if isinstance(origin, Mapping) and origin.get("kind") == "peer":
        return True
    if is_task_notification(dict(record)):
        return False
    return is_real_user_prompt(dict(record)) and is_agent_prompt_text(record_text(dict(record)))


def _read_tail_lines(path: str, tail_bytes: int = TAIL_BYTES) -> Optional[list[bytes]]:
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            if size > tail_bytes:
                handle.seek(size - tail_bytes)
                handle.readline()
            return handle.read().splitlines()
    except OSError:
        return None


def _cached_tail_verdict(
    family: str,
    path: Optional[str],
    classify_lines: Any,
    *,
    tail_bytes: int = TAIL_BYTES,
) -> Optional[bool]:
    if not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    cache_key = (family, path)
    with _CACHE_LOCK:
        hit = _CACHE.get(cache_key)
        if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
    lines = _read_tail_lines(path, tail_bytes=tail_bytes)
    if lines is None:
        return None
    verdict: Optional[bool] = classify_lines(lines)
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[cache_key] = (st.st_mtime_ns, st.st_size, verdict)
    return verdict


def _classify_claude_lines(lines: list[bytes]) -> Optional[bool]:
    for raw in reversed(lines):
        if not raw or len(raw) > MAX_LINE_BYTES or b'"user"' not in raw:
            continue
        try:
            record = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(record, dict) or record.get("type") != "user":
            continue
        if (
            record.get("isMeta") is True
            or record.get("isSidechain") is True
            or record.get("isCompactSummary") is True
            or record.get("toolUseResult") is not None
            or _is_tool_result_only(record)
            or is_task_notification(record)
            or is_interrupt(record)
            or is_local_command(record)
        ):
            continue
        if is_claude_peer_record(record):
            return True
        if is_real_user_prompt(record):
            return False
    return None


def _classify_codex_lines(lines: list[bytes]) -> Optional[bool]:
    for raw in reversed(lines):
        if not raw or len(raw) > MAX_LINE_BYTES or b'"user_message"' not in raw:
            continue
        try:
            record = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(record, dict) or record.get("type") != "event_msg":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "user_message":
            continue
        msg = payload.get("message")
        if isinstance(msg, str):
            return is_agent_prompt_text(msg)
    return None


def _classify_agy_lines(lines: list[bytes]) -> Optional[bool]:
    for raw in reversed(lines):
        if not raw or len(raw) > MAX_LINE_BYTES or b'"USER_INPUT"' not in raw:
            continue
        try:
            record = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(record, dict) or record.get("type") != "USER_INPUT":
            continue
        content = record.get("content")
        if isinstance(content, str):
            return is_agent_prompt_text(content)
    return None


def last_prompt_from_agent_claude(path: Optional[str]) -> Optional[bool]:
    return _cached_tail_verdict("claude", path, _classify_claude_lines)


def last_prompt_from_agent_codex(path: Optional[str]) -> Optional[bool]:
    return _cached_tail_verdict("codex", path, _classify_codex_lines)


def last_prompt_from_agent_agy(path: Optional[str]) -> Optional[bool]:
    return _cached_tail_verdict("agy", path, _classify_agy_lines)


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
