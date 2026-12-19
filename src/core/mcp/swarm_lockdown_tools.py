
from __future__ import annotations

from typing import Any

from src.core.mcp import route_adapters as ra


async def _log(call: ra.Call) -> Any:
    args = call.args
    return await call.route(limit=int(args.get("limit") or 100), agent_id=args.get("agent_id"), rule=args.get("rule"),
                            since=args.get("since"))


SPECS = (
    ra.RouteTool(
        name="swarm_lockdown_log", route="src.api.swarm_lockdown_routes:get_lockdown_log", gate=ra.READ,
        description="Read the lead lockdown's audit log, newest first: every call a project lead, company agent, SysOp or pinned "
                    "Task Manager seat had refused (enforce) or would have had refused (audit), with tool, rank, rule and outcome. "
                    "Filter by agent_id, rule or since (epoch seconds).",
        properties={"limit": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "rows, newest first (default 100)"},
                    "agent_id": {"type": "integer", "description": "only this Swarm agent's rows"},
                    "rule": {"type": "string", "description": "only this rule (not_allowed, read_deny, target_outside_swarm, ...)"},
                    "since": {"type": "number", "description": "only rows at or after this epoch second"}},
        invoke=_log, example={"limit": 5},
    ),
)

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)
