
from __future__ import annotations

import asyncio
from typing import Any

from src.core.mcp import route_adapters as ra
from src.core.mcp.caller import AgentCaller
from src.core.mcp.common import _ok
from src.core.mcp.events.catalog import EVENT_AGENT_MESSAGE, principal_id_for


def bridge_status(caller: AgentCaller) -> dict:
    from src.core.mcp.events import get_store, is_events_enabled

    sub = get_store().live_for_key(principal_id_for(caller), EVENT_AGENT_MESSAGE, {})
    return {
        "events_enabled": is_events_enabled(),
        "bridge": {
            "live": sub is not None,
            "subscription_id": sub.id if sub else None,
            "refresh_before": sub.refresh_before_iso() if sub else None,
        },
    }


async def connect_bridge_status(manager: Any, caller: AgentCaller, args: dict) -> dict:
    return _ok(await asyncio.to_thread(bridge_status, caller))


SPECS = (
    ra.RouteTool(
        name="connect_skill_get", route="src.api.connect_skill_routes:get_connect_skill", gate=ra.READ,
        description="The Carnivore Connect skill for ChatGPT: name, version, a sha256 per file and the files (SKILL.md, "
                    "agents/openai.yaml, assets/icon.svg) to install in ChatGPT Skills. Generic: no account, computer or "
                    "subscription ids.",
        invoke=lambda call: call.route(),
    ),
)

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)
READ_TOOLS["connect_bridge_status"] = (
    "Your account's one event bridge (agent.message, no filters): live, subscription_id and refresh_before, plus whether "
    "events are on. Call it before creating an automation: reuse a live bridge, never make a second one.",
    {}, [], connect_bridge_status,
)
