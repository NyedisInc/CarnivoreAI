
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional

from src.core.attention.transcript_records import is_interrupt
from src.core.attention.turn_counts import KIND_AGENT, async_launch, content_blocks
from src.core.subagents.workflow_ends import LAUNCH_MARK, launch_pair
from src.core.timeline import extract_moved, prompts
from src.core.timeline.context import ExtractContext, LineScope, ToolRef
from src.core.timeline.extract_ends import notification_events, result_ends
from src.core.timeline.extract_todo import TODO_TOOLS, created_events, todo_call_data
from src.core.timeline.identifiers import AGENT_ID_RE, AGENT_TOOLS, ident
from src.core.timeline.model import Kind
from src.core.transcript_contract.stop_reasons import END_STOPS

VIA_STOP_REASON, VIA_INTERRUPT, VIA_NOTIFICATION = "stop_reason", "interrupt", "notification"
VIA_SYNTHETIC_NO_RESPONSE = "synthetic_no_response"
END_NORMAL, END_INTERRUPTED = "normal", "interrupted"
END_ERROR, END_USAGE_LIMIT = "error", "usage_limit"

SYNTHETIC_MODEL = "<synthetic>"
NO_RESPONSE_TEXT = "No response requested."
UNFLAGGED_ERROR_RE = re.compile(r"^(?:API Error|Prompt is too long)")
CLOSED_BY_SYNTHETIC = VIA_SYNTHETIC_NO_RESPONSE
USAGE_LIMIT_RE = re.compile(r"\b(?:usage|rate) limit\b", re.I)

END_MAX_TOKENS = "max_tokens"
STOP_END: Mapping[str, str] = {"end_turn": END_NORMAL, "stop_sequence": END_NORMAL, "max_tokens": END_MAX_TOKENS,
                               "refusal": "refusal"}


def _is_interrupt(record: Mapping[str, Any]) -> bool:
    return is_interrupt({**record, "isSidechain": False})


def _turn_end(scope: LineScope, via: str, end: str, **extra: Any) -> None:
    merged = scope.close_turn()
    scope.emit(Kind.TURN_END, {"via": via, "end": end, "merged": True if merged else None, **extra})


def _content_bytes(content: Any) -> int:
    if isinstance(content, str):
        return len(content.encode("utf-8", "replace"))
    return len(json.dumps(content, ensure_ascii=False).encode("utf-8", "replace"))


def _record_tasks(ctx: ExtractContext, record: Mapping[str, Any], *, launch_possible: bool = True) -> Dict[str, Optional[str]]:
    launch = async_launch(record)
    task_ids: Dict[str, Optional[str]] = {}
    for block in content_blocks(record, "tool_result"):
        call_id = ident(block.get("tool_use_id")) or ""
        ref = ctx.tools.get(call_id)
        task_id = launch.task_id if launch and launch.tool_use_id in (None, call_id) else None
        if ref and ref.name in AGENT_TOOLS and task_id is None:
            found = AGENT_ID_RE.search(prompts.text_of(block.get("content")))
            task_id = found.group(1) if found else None
        if task_id and ref and ref.name in AGENT_TOOLS:
            ctx.tasks[task_id] = KIND_AGENT
        pair = launch_pair(prompts.text_of(block.get("content"))) if launch_possible else None
        if pair:
            ctx.workflows[pair[0]] = pair[1]
        task_ids[call_id] = task_id
    if launch and launch.kind != KIND_AGENT and launch.task_id:
        ctx.tasks[launch.task_id] = launch.kind
    return task_ids


def _send_success(ref: Optional[ToolRef], result: Any) -> Optional[bool]:
    flag = result.get("success") if ref and ref.name == "SendMessage" and isinstance(result, dict) else None
    return flag if isinstance(flag, bool) else None


def _tool_results(scope: LineScope) -> None:
    record, ctx = scope.record, scope.ctx
    task_ids = _record_tasks(ctx, record, launch_possible=scope.may_hold(LAUNCH_MARK))
    blocks = content_blocks(record, "tool_result")
    extract_moved.note_results(scope, blocks)
    for block in blocks:
        call_id = ident(block.get("tool_use_id"))
        ref = ctx.tools.get(call_id or "")
        scope.emit(Kind.TOOL_RESULT, {
            "tool_use_id": call_id, "name": ref.name if ref else None, "ok": block.get("is_error") is not True,
            "success": _send_success(ref, record.get("toolUseResult")),
            "bytes": _content_bytes(block.get("content")), "task_id": task_ids.get(call_id or ""),
        }, parent=ref.call_id if ref else None)
    launch = async_launch(record)
    if launch and launch.kind != KIND_AGENT and launch.task_id:
        ref = ctx.tools.get(launch.tool_use_id or "")
        scope.emit(Kind.BG_START, {
            "task_id": launch.task_id, "tool_use_id": launch.tool_use_id, "bg_kind": launch.kind,
            "workflow": ident(ctx.workflows.get(launch.task_id)),
        }, parent=ref.call_id if ref else None)
    result_ends(scope, blocks)
    created_events(scope, blocks)


def learn_inherited(ctx: ExtractContext, record: Mapping[str, Any]) -> None:
    if record.get("type") == "assistant":
        message = record.get("message") if isinstance(record.get("message"), dict) else {}
        for block in message.get("content") if isinstance(message.get("content"), list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use" and ident(block.get("id")):
                ctx.tools[ident(block["id"]) or ""] = ToolRef(ident(block.get("name")) or "", None)
    elif record.get("type") == "user":
        _record_tasks(ctx, record)


def user_record(scope: LineScope) -> None:
    record, ctx = scope.record, scope.ctx
    text = prompts.user_text(record)
    if record.get("isCompactSummary") is True:
        scope.emit(Kind.COMPACTION, {"phase": "summary"}, parent=ctx.compaction_id)
    elif _is_interrupt(record):
        _turn_end(scope, VIA_INTERRUPT, END_INTERRUPTED)
    elif content_blocks(record, "tool_result"):
        _tool_results(scope)
    elif prompts.is_task_notice(record, text):
        if ctx.turn is None or ctx.turn_ended:
            scope.open_turn()
        notification_events(scope, text)
    elif text.lstrip().startswith((prompts.COMMAND_NAME_PREFIX, prompts.LOCAL_OUTPUT_PREFIX)):
        output = text.lstrip().startswith(prompts.LOCAL_OUTPUT_PREFIX)
        scope.emit(Kind.COMMAND, {
            "name": ident(prompts.command_name(text)), "part": "output" if output else "invocation", "via": "user",
        })
    elif record.get("isMeta") is not True or prompts.is_delivered(record):
        _prompt(scope, text)
    else:
        _harness_prompt(scope, text)


def _prompt(scope: LineScope, text: str) -> None:
    record = scope.record
    body, wrapped = prompts.unwrap_pasted(text)
    scope.open_turn()
    origin, source = prompts.prompt_origin_source(record, body)
    scope.emit(Kind.PROMPT, {
        "origin": origin, "origin_source": source, "typed": True if prompts.is_typed(record) else None,
        "plain": prompts.is_plain(record, body), "wrapped": True if wrapped else None, "chars": len(body),
        "attachments": prompts.attachment_kinds(record) or None,
    })
    slash = prompts.slash_command_name(text)
    if slash:
        scope.emit(Kind.COMMAND, {"name": ident(slash), "part": "invocation", "via": "user"})


def _harness_prompt(scope: LineScope, text: str) -> None:
    uuid = scope.record.get("uuid")
    scope.ctx.harness_uuid = uuid if isinstance(uuid, str) else None
    scope.emit(Kind.HARNESS_PROMPT, {"chars": len(text), "source": ident(scope.record.get("promptSource")),
                                     "shape": prompts.harness_shape(text)})


def _tool_use(scope: LineScope, block: Mapping[str, Any], msg: Optional[str]) -> None:
    name, call_id = ident(block.get("name")) or "", ident(block.get("id"))
    tool_input = block.get("input") if isinstance(block.get("input"), dict) else {}
    skill = ident(tool_input.get("skill")) if name == "Skill" else None
    call = scope.emit(Kind.TOOL_CALL, {"tool_use_id": call_id, "name": name, "skill": skill}, msg=msg)
    if call_id:
        scope.ctx.tools[call_id] = ToolRef(name, call.id)
    extract_moved.note_call(scope, call_id, name)
    if name in AGENT_TOOLS:
        scope.emit(Kind.SUBAGENT_START, {"tool_use_id": call_id, "type": ident(tool_input.get("subagent_type")),
                                         "background": tool_input.get("run_in_background") is True or None},
                   parent=call.id, msg=msg)
    if name in TODO_TOOLS:
        scope.emit(Kind.TODO, todo_call_data(name, tool_input), parent=call.id, msg=msg)


def _blocks(scope: LineScope, blocks: List[Mapping[str, Any]], msg: Optional[str], model: Optional[str],
            final: bool, msg_text: bool = False) -> None:
    last_text = max((i for i, b in enumerate(blocks) if b.get("type") == "text"), default=-1)
    for index, block in enumerate(blocks):
        kind = block.get("type")
        if kind == "text":
            scope.emit(Kind.REPLY, {"model": model, "final": True if final and index == last_text else None,
                                    "chars": len(str(block.get("text") or "")), "msg_text": True if msg_text else None}, msg=msg)
        elif kind == "thinking":
            scope.emit(Kind.THINKING, {"chars": len(str(block.get("thinking") or ""))}, msg=msg)
        elif kind == "tool_use":
            _tool_use(scope, block, msg)
        else:
            scope.emit(Kind.UNKNOWN, {"record_type": "assistant", "block": ident(kind)}, msg=msg)


def _only_thinking(blocks: List[Mapping[str, Any]]) -> bool:
    return bool(blocks) and all(block.get("type") == "thinking" for block in blocks)


def _has_tool_use(blocks: List[Mapping[str, Any]]) -> bool:
    return any(block.get("type") == "tool_use" for block in blocks)


def _place_in_turn(scope: LineScope, msg: Optional[str], blocks: List[Mapping[str, Any]]) -> None:
    ctx = scope.ctx
    if ctx.turn is not None and not ctx.turn_ended:
        return
    same_message = bool(msg) and msg == ctx.closed_msg
    if ctx.turn is not None and ((same_message and _has_tool_use(blocks)) or ctx.closed_end in (END_MAX_TOKENS, CLOSED_BY_SYNTHETIC)):
        scope.reopen_turn()
    elif not same_message:
        scope.open_turn()


def assistant_record(scope: LineScope) -> None:
    record = scope.record
    message = record.get("message") if isinstance(record.get("message"), dict) else {}
    msg = ident(message.get("id"))
    if message.get("model") == SYNTHETIC_MODEL or record.get("isApiErrorMessage") is True or record.get("apiError"):
        _synthetic(scope, message)
        return
    stop = message.get("stop_reason")
    stop = stop if isinstance(stop, str) else None
    content = message.get("content") if isinstance(message.get("content"), list) else []
    blocks = [b for b in content if isinstance(b, dict)]
    _place_in_turn(scope, msg, blocks)
    closes = stop in END_STOPS and not _only_thinking(blocks) and not _has_tool_use(blocks)
    raw_id = message.get("id")
    _blocks(scope, blocks, msg, ident(message.get("model")), final=closes, msg_text=msg is None and isinstance(raw_id, str) and bool(raw_id))
    if closes:
        first = not scope.ctx.turn_ended
        _turn_end(scope, VIA_STOP_REASON, STOP_END[stop])
        if first:
            scope.ctx.closed_msg, scope.ctx.closed_end = msg, STOP_END[stop]


def _answers_harness_prompt(scope: LineScope) -> bool:
    parent = scope.record.get("parentUuid")
    return isinstance(parent, str) and parent == scope.ctx.harness_uuid


def _synthetic(scope: LineScope, message: Mapping[str, Any]) -> None:
    text = prompts.text_of(message.get("content")).strip()
    errored = (scope.record.get("isApiErrorMessage") is True or bool(scope.record.get("apiError"))
               or bool(UNFLAGGED_ERROR_RE.match(text)))
    limited = errored and bool(USAGE_LIMIT_RE.search(text))
    what = "usage_limit" if limited else "api_error" if errored else "info"
    scope.emit(Kind.NOTICE, {"what": what, "subtype": None if errored else "resume_placeholder"})
    if errored:
        _turn_end(scope, VIA_STOP_REASON, END_USAGE_LIMIT if limited else END_ERROR)
    elif text == NO_RESPONSE_TEXT and scope.tracks_turns and scope.ctx.turn is not None and not scope.ctx.turn_ended and not _answers_harness_prompt(scope):
        _turn_end(scope, VIA_SYNTHETIC_NO_RESPONSE, END_NORMAL)
        scope.ctx.closed_end = CLOSED_BY_SYNTHETIC
