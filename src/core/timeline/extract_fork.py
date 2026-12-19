
from __future__ import annotations

from typing import Any, Mapping, Optional, Set

from src.core.attention.turn_counts import content_blocks
from src.core.timeline.context import HEAD_CLOSED, HEAD_LAUNCH, HEAD_REF, HEAD_START, ExtractContext
from src.core.timeline.extract_message import learn_inherited
from src.core.timeline.identifiers import AGENT_TOOLS, ident
from src.core.timeline.model import FILE_KEY_MAIN

FORK_REF_TYPE: str = "fork-context-ref"


def _calls(record: Mapping[str, Any]) -> Set[str]:
    uses = content_blocks(record, "tool_use")
    if not uses or any(block.get("name") not in AGENT_TOOLS for block in uses):
        return set()
    return {i for i in (ident(block.get("id")) for block in uses) if i}


def _answers(record: Mapping[str, Any], calls: Set[str]) -> bool:
    return any(not calls or ident(block.get("tool_use_id")) in calls for block in content_blocks(record, "tool_result"))


def note_line(ctx: ExtractContext, record_type: Optional[str]) -> None:
    if ctx.fork_head == HEAD_START and record_type != FORK_REF_TYPE:
        ctx.fork_head = HEAD_CLOSED


def oversize(ctx: ExtractContext) -> bool:
    if ctx.fork_head == HEAD_REF:
        ctx.fork_head, ctx.fork_calls = HEAD_LAUNCH, frozenset()
        return True
    if ctx.fork_head == HEAD_LAUNCH:
        ctx.fork_head = HEAD_CLOSED
        return True
    note_line(ctx, None)
    return False


def note_ref(ctx: ExtractContext, record: Mapping[str, Any]) -> None:
    if ctx.fork_head == HEAD_START and ctx.file_key != FILE_KEY_MAIN and record.get("agentId") == ctx.file_key:
        ctx.fork_head = HEAD_REF


def copied(ctx: ExtractContext, record: Mapping[str, Any]) -> bool:
    kind = record.get("type")
    if ctx.fork_head == HEAD_CLOSED or kind not in ("user", "assistant"):
        return False
    head, ctx.fork_head = ctx.fork_head, HEAD_CLOSED
    calls = _calls(record) if kind == "assistant" else set()
    if head == HEAD_REF and calls:
        ctx.fork_calls, ctx.fork_head = frozenset(calls), HEAD_LAUNCH
    elif not (head == HEAD_LAUNCH and kind == "user" and _answers(record, set(ctx.fork_calls))):
        return False
    learn_inherited(ctx, record)
    return True
