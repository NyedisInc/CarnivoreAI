
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from src.core.attention.turn_counts import content_blocks
from src.core.timeline.moves import record_move_kind
from src.core.timeline.context import LineScope
from src.core.timeline.identifiers import AGENT_TOOLS, ident
from src.core.timeline.model import FILE_KEY_MAIN, STATUS_ABANDONED, Kind

VIA_MOVED_ON: str = "moved_on"
MAX_OPEN_AGENTS: int = 256
MAX_ANSWERED_AGENTS: int = 1024


def _bounded_add(table: Dict[str, None], key: str, limit: int) -> None:
    table[key] = None
    while len(table) > limit:
        del table[next(iter(table))]


def note_call(scope: LineScope, call_id: Optional[str], name: str) -> None:
    if call_id and name in AGENT_TOOLS and call_id not in scope.ctx.answered_agents:
        _bounded_add(scope.ctx.open_agents, call_id, MAX_OPEN_AGENTS)


def note_results(scope: LineScope, blocks: List[Mapping[str, Any]]) -> None:
    ctx = scope.ctx
    for block in blocks:
        call_id = ident(block.get("tool_use_id")) or ""
        ref = ctx.tools.get(call_id)
        if call_id and (ref is None or ref.name in AGENT_TOOLS):
            ctx.open_agents.pop(call_id, None)
            _bounded_add(ctx.answered_agents, call_id, MAX_ANSWERED_AGENTS)


def settle(scope: LineScope) -> None:
    ctx, record = scope.ctx, scope.record
    if not ctx.open_agents or (scope.thread == "side" and ctx.file_key == FILE_KEY_MAIN):
        return
    if record.get("type") == "user" and content_blocks(record, "tool_result"):
        return
    if record_move_kind(record, False) is None:
        return
    for call_id in list(ctx.open_agents):
        del ctx.open_agents[call_id]
        ref = ctx.tools.get(call_id)
        scope.emit(Kind.SUBAGENT_END, {"tool_use_id": call_id, "status": STATUS_ABANDONED, "via": VIA_MOVED_ON}, parent=ref.call_id if ref else None)
