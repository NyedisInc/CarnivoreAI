
from __future__ import annotations

from typing import Any

from fastapi.encoders import jsonable_encoder

from src.core.mcp import route_adapters as ra, session_target
from src.core.mcp.common import ToolError


def _enabled(args: dict) -> bool:
    value = args.get("enabled")
    if not isinstance(value, bool):
        raise ToolError("enabled must be true or false")
    return value


async def _check(args: dict, _target: Any) -> None:
    _enabled(args)


async def _set(call: ra.Call) -> dict:
    from src.models.auto_sleep import KeepAwakeWrite

    state = jsonable_encoder(await call.route(KeepAwakeWrite(session_uuid=call.session_uuid, keep_awake=_enabled(call.args)),
                                              call.request))
    return {"session_uuid": call.session_uuid, "keep_awake": call.session_uuid in state.get("keep_awake_session_uuids", ()),
            "keep_awake_sessions": state.get("keep_awake", []), "mac_awake_state": state.get("mac_awake_state")}


SPECS = (
    ra.RouteTool(
        name="session_keep_awake_set", route="src.api.auto_sleep_routes:put_keep_awake", gate=ra.ARRANGE,
        description="Turn one session's coffee cup (keep awake) on or off: enabled true keeps it out of auto-sleep and holds the "
                    "computer awake while it runs, false lets it sleep again. Idempotent. Other sessions are not touched. "
                    "An external token's call waits for the owner's approval unless Beast Mode is armed.",
        properties={"enabled": {"type": "boolean", "description": "true turns the coffee cup on, false turns it off."}},
        required=("enabled",), reach=session_target.STORED, needs_uuid=True, invoke=_set, precheck=_check,
        example={"enabled": True},
    ),
)

ALWAYS_WAIT_NAMES: frozenset = frozenset()

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)
