
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

import structlog

from src.core.timeline import bodies, step_scan, step_text, step_view
from src.core.timeline.context import ExtractContext
from src.core.timeline.extract import MAX_LINE_BYTES, extract_line
from src.core.timeline.identifiers import AGENT_ID_RE, AGENT_TOOLS
from src.core.timeline.model import FILE_KEY_MAIN, SAFE_AGENT_ID, Kind
from src.core.timeline.step_kinds import kind_of, target_of
from src.core.transcript_manifest.tail import line_serial

MAX_LIST_IDS: int = 100
class TooManyIds(ValueError):
    pass


BAD_ID, OTHER_SESSION, STALE, NOT_A_STEP, GONE, TOO_LARGE, MALFORMED = (
    "bad_id", "other_session", "stale", "not_a_step", "transcript_unavailable", "too_large", "malformed")
_DATA_ERRORS = (ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError)
log = structlog.get_logger(__name__)
_CALL_KINDS = frozenset({Kind.TOOL_CALL, Kind.SUBAGENT_START, Kind.TODO})

Locate = Callable[[str, str], str]


class Unavailable(Exception):

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Call:

    real: str
    ident: bodies.EventId
    call_id: str
    block: Dict[str, Any]
    record: Dict[str, Any]
    end: int


def _line_events(ident: bodies.EventId, body: bytes, family: str) -> list:
    ctx = ExtractContext(conv=ident.conv, file_key=ident.file_key, family=family)
    return extract_line(ctx, body, ident.offset, serial=line_serial(body))


def _call_event_index(events: list, n: int) -> Optional[int]:
    event = events[n]
    if event.kind is Kind.TOOL_CALL:
        return n
    if event.kind in _CALL_KINDS and event.parent:
        try:
            parent = bodies.parse_event_id(event.parent)
        except bodies.EventIdError:
            return None
        return parent.n if parent.n < len(events) and events[parent.n].kind is Kind.TOOL_CALL else None
    return None


def _block_of(record: Dict[str, Any], call_id: str) -> Optional[Dict[str, Any]]:
    return next((b for b in bodies.blocks_of(record) if b.get("type") == "tool_use" and b.get("id") == call_id), None)


def _parse_record(body: bytes) -> Dict[str, Any]:
    try:
        record = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise Unavailable(MALFORMED) from exc
    if not isinstance(record, dict):
        raise Unavailable(MALFORMED)
    return record


def _result_event_call(real: str, ident: bodies.EventId, event: Any) -> Call:
    from src.core.timeline import cursor as cursors  # noqa: PLC0415

    call_id = event.data.get("tool_use_id")
    start = cursors.line_start_before(real, ident.offset)
    if not isinstance(call_id, str) or start is None:
        raise Unavailable(NOT_A_STEP)
    half = step_scan.backward_call(real, start, call_id)
    if half is None or half.record is None or half.block is None:
        raise Unavailable(STALE)
    return Call(real, ident, call_id, half.block, half.record, half.end)


def find_call(real: str, ident: bodies.EventId, family: str) -> Call:
    body = bodies.read_line(real, ident)
    if len(body) > MAX_LINE_BYTES:
        raise Unavailable(TOO_LARGE)
    events = _line_events(ident, body, family)
    if ident.n >= len(events):
        raise bodies.StaleEvent("that line does not make that many events")
    if events[ident.n].kind is Kind.TOOL_RESULT:
        return _result_event_call(real, ident, events[ident.n])
    index = _call_event_index(events, ident.n)
    if index is None:
        raise Unavailable(NOT_A_STEP)
    record = _parse_record(body)
    call_id = events[index].data.get("tool_use_id")
    block = _block_of(record, call_id) if isinstance(call_id, str) else None
    if block is None:
        raise Unavailable(MALFORMED)
    return Call(real, ident, call_id, block, record, ident.offset)


def _summary(call: Call, working_dir: Optional[str], relative: bool, result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    name = call.block.get("name") if isinstance(call.block.get("name"), str) else ""
    shown_name = step_text.clean_name(name)
    try:
        view = step_view.target_view(call.block.get("input"))
        target = target_of(name, view, working_dir, relative, finish=step_text.one_line, shown_name=shown_name)
    except _DATA_ERRORS as exc:
        log.warning("timeline_step_target_failed", error=type(exc).__name__)
        target = ""
    kind = kind_of(name)
    summary: Dict[str, Any] = {"kind": kind, "name": shown_name, "target": target}
    if kind == "question":
        summary["questions"] = step_view.question_list(call.block.get("input"), result.get("toolUseResult") if result else None)
    return summary


def _unavailable(event_id: str, reason: str) -> Dict[str, Any]:
    return {"id": event_id, "available": False, "reason": reason}


def _log_unreadable(exc: BaseException) -> None:
    log.warning("timeline_step_unreadable", error=type(exc).__name__, errno=getattr(exc, "errno", None))


def _failure(exc: BaseException, event_id: str) -> Dict[str, Any]:
    if isinstance(exc, bodies.EventIdError):
        return _unavailable(event_id, BAD_ID)
    if isinstance(exc, bodies.StaleEvent):
        return _unavailable(event_id, STALE)
    if isinstance(exc, Unavailable):
        return _unavailable(event_id, exc.reason)
    if isinstance(exc, OSError):
        _log_unreadable(exc)
        return _unavailable(event_id, GONE)
    log.warning("timeline_step_malformed", error=type(exc).__name__)
    return _unavailable(event_id, MALFORMED)


_ENTRY_ERRORS = (bodies.EventIdError, bodies.StaleEvent, Unavailable, OSError, *_DATA_ERRORS)


def _find_all(ids: List[str], locate: Locate, family: str, working_dir: Optional[str], relative: bool) -> Dict[str, Any]:
    found: Dict[str, Any] = {}
    for event_id in ids:
        if event_id in found:
            continue
        try:
            ident = bodies.parse_event_id(event_id)
            call = find_call(locate(ident.conv, ident.file_key), ident, family)
            found[event_id] = (call, {"id": event_id, "available": True, **_summary(call, working_dir, relative)})
        except _ENTRY_ERRORS as exc:
            found[event_id] = _failure(exc, event_id)
    return found


def _settle_all(found: Dict[str, Any], locate: Locate) -> None:
    by_file: Dict[Any, List[str]] = {}
    for event_id, held in found.items():
        if isinstance(held, tuple):
            by_file.setdefault((held[0].real, held[0].ident.file_key == FILE_KEY_MAIN), []).append(event_id)
    for (real, main_file), event_ids in by_file.items():
        try:
            size = os.stat(real).st_size
            wants = [step_scan.Want(found[i][0].call_id, found[i][0].end, _message_id(found[i][0])) for i in event_ids]
            scanned = step_scan.forward_results(real, wants, size, main_file)
        except (OSError, *_DATA_ERRORS) as exc:
            for event_id in event_ids:
                found[event_id] = _failure(exc, event_id)
            continue
        for event_id in event_ids:
            call, entry = found[event_id]
            half = scanned[call.call_id][0]
            state, _, ended = _settled(*scanned[call.call_id])
            found[event_id] = {**entry, "state": state, "started": _stamp(call.record.get("timestamp")), "ended": ended,
                               **_list_agent(entry, call, half, locate), **_list_questions(entry, call, half)}


def _list_questions(entry: Dict[str, Any], call: Call, half: Optional[step_scan.Half]) -> Dict[str, Any]:
    if entry["kind"] != "question":
        return {}
    return {"questions": step_view.question_list(call.block.get("input"), half.record.get("toolUseResult") if half is not None and half.record is not None else None)}


def _list_agent(entry: Dict[str, Any], call: Call, half: Optional[step_scan.Half], locate: Locate) -> Dict[str, Any]:
    if entry["kind"] != "agent":
        return {}
    shown = _text_of(half.block) if half is not None and half.block is not None else None
    return {"agent": _agent_of(call, half.record if half is not None else None, shown, locate)}


def read_list(ids: List[str], locate: Locate, family: str, working_dir: Optional[str], relative: bool) -> List[Dict[str, Any]]:
    if len(ids) > MAX_LIST_IDS:
        raise TooManyIds(f"at most {MAX_LIST_IDS} ids at a time")
    found = _find_all(ids, locate, family, working_dir, relative)
    _settle_all(found, locate)
    return [found[i] for i in ids]


def _text_of(block: Dict[str, Any]) -> Dict[str, Any]:
    text, cut, chars = step_text.result_text(block.get("content"))
    return {"text": text, "truncated": cut, "chars": chars}


def _agent_of(call: Call, record: Optional[Dict[str, Any]], result: Optional[Dict[str, Any]], locate: Locate) -> Optional[Dict[str, Any]]:
    if call.block.get("name") not in AGENT_TOOLS:
        return None
    agent = _agent_id_of_result(record, result)
    if agent is not None and not SAFE_AGENT_ID.fullmatch(agent):
        return None
    from src.core.timeline import agent_meta, files  # noqa: PLC0415

    try:
        listed = files.agent_files(locate(call.ident.conv, FILE_KEY_MAIN))
    except Unavailable:
        listed = {}
    except OSError as exc:
        _log_unreadable(exc)
        listed = {}
    if agent is None:
        agent = agent_meta.agent_id_for_call(listed, call.call_id)
    if agent is None:
        return None
    return {"id": agent, "thread": f"agent:{agent}" if agent in listed else None}


def _agent_id_of_result(record: Optional[Dict[str, Any]], result: Optional[Dict[str, Any]]) -> Optional[str]:
    meta = record.get("toolUseResult") if record is not None else None
    agent = meta.get("agentId") if isinstance(meta, dict) else None
    if not isinstance(agent, str) and result is not None:
        found = AGENT_ID_RE.search(result["text"])
        agent = found.group(1) if found else None
    return agent if isinstance(agent, str) else None


_NO_RESULT_STATE = {step_scan.ENDED_AT_EOF: "running", step_scan.ENDED_MOVED_ON: "interrupted", step_scan.ENDED_AT_LIMIT: "unknown"}


def _message_id(call: Call) -> Optional[str]:
    message = call.record.get("message")
    found = message.get("id") if isinstance(message, dict) else None
    return found if isinstance(found, str) else None


def _stamp(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _settled(half: Optional[step_scan.Half], ended: str) -> "tuple[str, bool, Optional[str]]":
    if half is None:
        return _NO_RESULT_STATE[ended], False, None
    if half.block is None or half.record is None:
        return "unknown", False, None
    failed = half.block.get("is_error") is True
    return ("failed" if failed else "done"), failed, _stamp(half.record.get("timestamp"))


def _outcome(call: Call, size: int) -> Dict[str, Any]:
    half, ended = step_scan.forward_result(call.real, call.call_id, call.end, size, _message_id(call), call.ident.file_key == FILE_KEY_MAIN)
    state, failed, stamp = _settled(half, ended)
    if half is None:
        return {"state": state, "failed": False, "result": None, "error": None, "ended": None, "record": None}
    if half.block is None or half.record is None:
        return {"state": state, "failed": False, "result": {"text": "", "truncated": True, "chars": None}, "error": None, "ended": None, "record": None}
    shown = _text_of(half.block)
    return {"state": state, "failed": failed, "result": None if failed else shown, "error": shown if failed else None, "ended": stamp,
            "record": half.record}


def read_detail(event_id: str, locate: Locate, family: str, working_dir: Optional[str], relative: bool) -> Dict[str, Any]:
    ident = bodies.parse_event_id(event_id)
    try:
        call = find_call(locate(ident.conv, ident.file_key), ident, family)
        outcome = _outcome(call, os.stat(call.real).st_size)
        summary = _summary(call, working_dir, relative, outcome["record"])
        fields, cut, total = step_text.compact_input(call.block.get("input"))
        agent = _agent_of(call, outcome["record"], outcome["result"] or outcome["error"], locate)
    except bodies.StaleEvent:
        return _unavailable(event_id, STALE)
    except Unavailable as exc:
        return _unavailable(event_id, exc.reason)
    except OSError as exc:
        _log_unreadable(exc)
        return _unavailable(event_id, GONE)
    except _DATA_ERRORS as exc:
        log.warning("timeline_step_malformed", error=type(exc).__name__)
        return _unavailable(event_id, MALFORMED)
    return {"id": event_id, "available": True, **summary, "started": _stamp(call.record.get("timestamp")),
            "ended": outcome["ended"], "state": outcome["state"], "failed": outcome["failed"], "input": fields, "input_truncated": cut,
            "input_chars": total, "result": outcome["result"], "error": outcome["error"], "agent": agent}
