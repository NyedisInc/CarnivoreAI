
from __future__ import annotations

from typing import Any

from src.api.whoami_routes import DeviceNameRequest
from src.core.mcp import route_adapters as ra
from src.core.mcp.approvals.cut import cut
from src.core.ui_preferences.constants import DEVICE_ID_PATTERN, DEVICE_NAME_MAX


async def _set(call: ra.Call) -> Any:
    return await call.route(call.args["device"], DeviceNameRequest(name=call.args.get("name")), call.request)


SPECS = (
    ra.RouteTool(
        name="device_name_set", route="src.api.whoami_routes:set_device_name", gate=ra.ACT,
        description="Name a device the owner types from (a browser or the app), so whoami shows that name instead of a generic one like "
                    "'browser on macOS'. device is the device_id from whoami's watching block; null name clears the name. Waits for the owner.",
        properties={"device": {"type": "string", "pattern": DEVICE_ID_PATTERN, "description": "device_id from whoami watching"},
                    "name": {"type": ["string", "null"], "maxLength": DEVICE_NAME_MAX, "description": "the name to show; null clears it"}},
        required=("device",), invoke=_set,
        summary=lambda args, _t: f"name device {str(args.get('device'))[:8]}... as {cut(args.get('name'), DEVICE_NAME_MAX)!r}",
        example={"device": "k3x9f0a1b2c3", "name": "my laptop"},
    ),
)

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)
