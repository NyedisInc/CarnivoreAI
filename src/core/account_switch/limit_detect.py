
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping, Optional

from src.core.attention.usage_limit import LimitStop, is_limit_stop, is_limit_text, parse_limit_stop
from src.core.session_status_seed_records import parse_timestamp

PANE_TAIL_LINES = 15


def is_limit_record(record: Mapping[str, Any]) -> bool:
    return is_limit_stop(record)


def transcript_blocked(records: Iterable[Mapping[str, Any]]) -> bool:
    last = last_turn(records)
    return last is not None and is_limit_record(last)


def last_turn(records: Iterable[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    last = None
    for record in records:
        if (
            isinstance(record, Mapping)
            and record.get("type") in ("user", "assistant")
            and record.get("isSidechain") is not True
        ):
            last = record
    return last


def last_limit_stop(records: Iterable[Mapping[str, Any]]) -> Optional[LimitStop]:
    return parse_limit_stop(last_turn(records))


def pane_blocked(screen: Optional[str]) -> bool:
    if not screen:
        return False
    lines = [line for line in screen.splitlines() if line.strip()]
    return any(is_limit_text(line) for line in lines[-PANE_TAIL_LINES:])


PANE_STOP_PREFIX = "pane:"

PANE_FOOTER_LINES = 20

_RULE = re.compile(r"^\s*[\u2500\u2501]{8,}\s*$")

_BANNER = re.compile(r"^\s*\u26a0\s+Usage limit reached\s+\u00b7\s+limit resets\s+(?P<at>\S.*?)\s*$")

_PAUSED_ROW = re.compile(r"^\s*\u23f8\s+\S.*?\s+paused\s+\u00b7\s+usage limit resets at\s+(?P<at>\S.*?)\s*$")


_MENU_HEADER = re.compile(r"^\s*What do you want to do\?\s*$")
_MENU_STOP = re.compile(r"^\s*[\u276f>]?\s*\d\.\s+Stop and wait for limit to reset\s*$")
_MENU_WAIT = re.compile(r"^\s*[\u276f>]?\s*\d\.\s+Wait here, then continue automatically at\s+(?P<at>\S.*?)\s*$")
_MENU_CREDITS = re.compile(r"^\s*[\u276f>]?\s*\d\.\s+Switch to usage credits\s*$")

_MENU_OPTION_LINES = 4

MENU_LABEL = "menu"


def _menu_label(screen: str) -> Optional[str]:
    lines = [line for line in screen.splitlines() if line.strip()]
    tail = lines[-PANE_TAIL_LINES:]
    for index, line in enumerate(tail):
        if not _MENU_HEADER.match(line):
            continue
        options = tail[index + 1:index + 1 + _MENU_OPTION_LINES]
        if any(_MENU_STOP.match(o) for o in options) and any(_MENU_CREDITS.match(o) for o in options):
            return next((m.group("at") for m in map(_MENU_WAIT.match, options) if m), MENU_LABEL)
    return None


def pane_stop_label(screen: Optional[str]) -> Optional[str]:
    if not screen:
        return None
    menu = _menu_label(screen)
    if menu is not None:
        return menu
    lines = screen.splitlines()
    rules = [i for i, line in enumerate(lines) if _RULE.match(line)]
    if not rules:
        return None
    footer = [line for line in lines[rules[-1] + 1:] if line.strip()][:PANE_FOOTER_LINES]
    banner = next((m.group("at") for m in map(_BANNER.match, footer) if m), None)
    if banner is not None:
        return banner
    return next((m.group("at") for m in map(_PAUSED_ROW.match, footer) if m), None)


def is_pane_stop(stop: Optional[Any]) -> bool:
    return stop is not None and isinstance(stop.uuid, str) and stop.uuid.startswith(PANE_STOP_PREFIX)


CODEX_MAX_LINE_BYTES = 64 * 1024

_CODEX_PANE_LIMIT = re.compile(
    r"(?:\u25a0\s*Usage limit reached\.|You['’]ve reached your usage limit\.)",
    re.IGNORECASE,
)


def codex_last_limit_stop(lines: Iterable[str]) -> Optional[LimitStop]:
    stop: Optional[LimitStop] = None
    for raw in lines:
        if not raw or len(raw) > CODEX_MAX_LINE_BYTES:
            continue
        if "event_msg" not in raw:
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("type") != "event_msg":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        ptype = payload.get("type")
        if ptype == "user_message":
            stop = None
        elif ptype == "task_complete":
            error = payload.get("error")
            if isinstance(error, dict) and error.get("codex_error_info") == "usage_limit_exceeded":
                raw_ts = record.get("timestamp")
                ts = parse_timestamp(raw_ts)
                turn_id = payload.get("turn_id")
                key = str(turn_id).strip() if isinstance(turn_id, str) and turn_id.strip() else str(raw_ts or "")
                stop = LimitStop(
                    uuid=f"codex:{key}" if key else None,
                    timestamp=ts,
                    resets_at=None,
                    rate_limit_type=None,
                )
            else:
                stop = None
    return stop


def codex_pane_stop_label(screen: Optional[str]) -> Optional[str]:
    if not screen:
        return None
    lines = [line for line in screen.splitlines() if line.strip()]
    if any(_CODEX_PANE_LIMIT.search(line) for line in lines[-PANE_TAIL_LINES:]):
        return "codex-limit"
    return None
