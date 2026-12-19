
from __future__ import annotations

from typing import List, Optional

from src.core.attention.turn_counts import KIND_AGENT, KIND_WORKFLOW
from src.core.subagents.parent_index import _stopped_agent as stopped_agent  # noqa: PLC2701
from src.core.subagents.workflow_ends import TERMINAL_STATUSES
from src.core.timeline import prompts
from src.core.timeline.context import LineScope
from src.core.timeline.identifiers import AGENT_ID_RE, AGENT_TOOLS, ident
from src.core.timeline.model import END_STATUSES, FILE_KEY_MAIN, STATUS_CANCELLED, STATUS_FAILED, STATUS_STOPPED, VIA_ENQUEUE, Kind
from src.core.timeline.notices import ASYNC_LAUNCH_TEXT, NOTICE_MARK, NoticeBlock, is_notice_text, notice_blocks

VIA_NOTIFICATION, VIA_RESULT, VIA_TASKSTOP = "notification", "result", "taskstop"
_INLINE_RESULT_KEY = "totalDurationMs"


def _workflow_folder(scope: LineScope, block: NoticeBlock, task_id: Optional[str], spare: List[str]) -> Optional[str]:
    folder = scope.ctx.workflows.get(task_id or "")
    if folder is None and len(block.task_ids) == 1 and spare:
        folder = spare[0]
    if folder in spare:
        spare.remove(folder)
    return folder


def _block_ends(scope: LineScope, block: NoticeBlock, via: str) -> None:
    ctx, status = scope.ctx, ident(block.status)
    if not block.status:
        return
    single = len(block.task_ids) == 1
    terminal = block.status in TERMINAL_STATUSES
    spare = list(block.folders) if terminal else []
    parked = True if block.parked else None
    for task_id in block.task_ids:
        tool_use_id = block.tool_use_id if single else None
        bg_kind = ctx.tasks.get(task_id or "")
        ref = ctx.tools.get(tool_use_id or "")
        if bg_kind is None and ref and ref.name in AGENT_TOOLS:
            bg_kind = KIND_AGENT
        if bg_kind == KIND_AGENT:
            scope.emit(Kind.SUBAGENT_END, {"agent_id": ident(task_id), "tool_use_id": ident(tool_use_id), "status": status,
                                           "via": via, "parked": parked})
            continue
        folder = _workflow_folder(scope, block, task_id, spare) if terminal else None
        scope.emit(Kind.BG_END, {"task_id": ident(task_id), "tool_use_id": ident(tool_use_id), "bg_kind": bg_kind,
                                 "status": status, "via": via, "parked": parked, "workflow": ident(folder)})
    for folder in spare:
        scope.emit(Kind.BG_END, {"bg_kind": KIND_WORKFLOW, "status": status, "via": via, "workflow": ident(folder)})


def notification_events(scope: LineScope, text: str) -> None:
    blocks = notice_blocks(text)
    for block in blocks:
        _block_ends(scope, block, VIA_NOTIFICATION)
    first = blocks[0]
    scope.emit(Kind.NOTICE, {"what": "task_notification", "task_id": ident(first.task_ids[0]), "status": ident(first.status)})


def enqueue_ends(scope: LineScope, content: str) -> None:
    if scope.may_hold(NOTICE_MARK) and is_notice_text(content):
        for block in notice_blocks(content):
            _block_ends(scope, block, VIA_ENQUEUE)


def _sync_ends_it(result: dict) -> bool:
    return "agentId" in result and result.get("isAsync") is not True and result.get("status") in END_STATUSES


def _sync_ends(scope: LineScope, result: dict, blocks: List[dict]) -> None:
    status = result.get("status")
    if not _sync_ends_it(result):
        return
    for block in blocks:
        call_id = ident(block.get("tool_use_id"))
        ref = scope.ctx.tools.get(call_id or "")
        if call_id and ref and ref.name in AGENT_TOOLS:
            scope.emit(Kind.SUBAGENT_END, {"agent_id": ident(result.get("agentId")), "tool_use_id": call_id,
                                           "status": ident(status), "via": VIA_RESULT}, parent=ref.call_id)


def _bare_ends(scope: LineScope, blocks: List[dict]) -> None:
    for block in blocks:
        call_id = ident(block.get("tool_use_id"))
        ref = scope.ctx.tools.get(call_id or "")
        text = prompts.text_of(block.get("content"))
        if call_id and ref and ref.name in AGENT_TOOLS and block.get("is_error") is not True and not text.lstrip().startswith(ASYNC_LAUNCH_TEXT):
            found = AGENT_ID_RE.search(text)
            scope.emit(Kind.SUBAGENT_END, {"agent_id": found.group(1) if found else None, "tool_use_id": call_id,
                                           "via": VIA_RESULT}, parent=ref.call_id)


_INTERRUPT_MARK = "[Request interrupted by user"
_REFUSED_MARKS = ("The user doesn't want to proceed", "PreToolUse:", "Permission for this action was denied", "auto mode")


def _rejected_status(text: str) -> str:
    head = text.lstrip()
    if head.startswith(_INTERRUPT_MARK):
        return STATUS_STOPPED
    return STATUS_CANCELLED if any(mark in head for mark in _REFUSED_MARKS) else STATUS_FAILED


def _rejected_ends(scope: LineScope, blocks: List[dict]) -> None:
    result = scope.record.get("toolUseResult")
    if isinstance(result, dict) and _sync_ends_it(result):
        return
    for block in blocks:
        call_id = ident(block.get("tool_use_id"))
        ref = scope.ctx.tools.get(call_id or "")
        if call_id and ref and ref.name in AGENT_TOOLS and block.get("is_error") is True:
            status = _rejected_status(prompts.text_of(block.get("content")))
            scope.emit(Kind.SUBAGENT_END, {"tool_use_id": call_id, "status": status, "via": VIA_RESULT}, parent=ref.call_id)


def _stopped_ends(scope: LineScope) -> None:
    agent = stopped_agent(scope.record)
    if agent and ident(agent):
        scope.emit(Kind.SUBAGENT_END, {"agent_id": ident(agent), "status": STATUS_STOPPED, "via": VIA_TASKSTOP})


def _inline_ends(scope: LineScope, result: dict, blocks: List[dict]) -> None:
    if "agentId" in result or "isAsync" in result or "status" in result or _INLINE_RESULT_KEY not in result:
        return
    for block in blocks:
        call_id = ident(block.get("tool_use_id"))
        ref = scope.ctx.tools.get(call_id or "")
        if call_id and ref and ref.name in AGENT_TOOLS and block.get("is_error") is not True:
            scope.emit(Kind.SUBAGENT_END, {"tool_use_id": call_id, "status": "completed", "via": VIA_RESULT}, parent=ref.call_id)


def result_ends(scope: LineScope, blocks: List[dict]) -> None:
    result = scope.record.get("toolUseResult")
    _rejected_ends(scope, blocks)
    if isinstance(result, dict):
        _sync_ends(scope, result, blocks)
        _inline_ends(scope, result, blocks)
        _stopped_ends(scope)
    elif "toolUseResult" not in scope.record and scope.ctx.file_key != FILE_KEY_MAIN:
        _bare_ends(scope, blocks)
