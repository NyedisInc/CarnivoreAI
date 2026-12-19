
from __future__ import annotations

from typing import Any

from src.core.mcp import route_adapters as ra


async def _data(call: ra.Call) -> Any:
    return await call.route(call.request, fresh=bool(call.args.get("fresh", False)))


SPECS = (
    ra.RouteTool(
        name="session_data_get", route="src.api.sessions_data_routes:get_sessions_data", gate=ra.READ,
        description="Every project and session with state (live, asleep, closed, offloaded), created and last active time, idle days, size on disk, backup "
                    "(covered, behind, none), offload state and hold expiry, creator (owner, agent), plus totals. Size, backup and offload are null while "
                    "the save plugin is off (never zero). fresh: skip the 5 second cache.",
        properties={"fresh": {"type": "boolean"}}, invoke=_data, example={},
    ),
)

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)
