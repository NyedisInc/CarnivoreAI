
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional

from cplug_sdk import HostError, Plugin

import rtk_ops

plugin = Plugin()


def _extract_body(request: Any) -> Dict[str, Any]:
    if not isinstance(request, dict):
        return {}
    body = request.get("body")
    if isinstance(body, dict):
        return body
    return request


def _extract_harnesses(payload: Dict[str, Any]) -> Optional[List[str]]:
    raw = payload.get("harnesses")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    single = payload.get("harness")
    if isinstance(single, str) and single.strip():
        return [single.strip()]
    return None


async def _notify_safe(title: str, body: str) -> None:
    try:
        await plugin.host.notify.toast(title=title, body=body)
    except (HostError, AttributeError, RuntimeError):
        pass


@plugin.route("status")
async def route_status(_request: Dict[str, Any]) -> Dict[str, Any]:
    data = await asyncio.to_thread(rtk_ops.collect_status)
    return {"status": 200, "body": data}


@plugin.route("install")
async def route_install(request: Dict[str, Any]) -> Dict[str, Any]:
    payload = _extract_body(request)
    harnesses = _extract_harnesses(payload)
    upgrade = bool(payload.get("upgrade", False))
    result = await asyncio.to_thread(rtk_ops.one_click_setup, harnesses, upgrade=upgrade)
    if result.get("ok"):
        st = result.get("status") or {}
        await _notify_safe(
            "RTK connected",
            f"rtk {st.get('version') or ''} wired to {st.get('connected_count', 0)}/{st.get('total_harnesses', 4)} harnesses.",
        )
    return {"status": 200 if result.get("ok") else 409, "body": result}


@plugin.route("wire")
async def route_wire(request: Dict[str, Any]) -> Dict[str, Any]:
    payload = _extract_body(request)
    harnesses = _extract_harnesses(payload)
    wire_res = await asyncio.to_thread(rtk_ops.wire_harnesses, harnesses)
    status = await asyncio.to_thread(rtk_ops.collect_status)
    return {"status": 200 if wire_res.get("ok") else 409, "body": {"ok": wire_res.get("ok"), "wire": wire_res, "status": status}}


@plugin.route("uninstall")
async def route_uninstall(request: Dict[str, Any]) -> Dict[str, Any]:
    payload = _extract_body(request)
    harnesses = _extract_harnesses(payload)
    unwire_res = await asyncio.to_thread(rtk_ops.unwire_harnesses, harnesses)
    status = await asyncio.to_thread(rtk_ops.collect_status)
    return {"status": 200 if unwire_res.get("ok") else 409, "body": {"ok": unwire_res.get("ok"), "uninstall": unwire_res, "status": status}}


@plugin.tool(
    "rtk_status",
    "Inspect RTK binary version, token savings summary, and hook connection status across Claude Code, Codex CLI, Google Antigravity, Gemini CLI, and Carnivore accounts.",
    {"type": "object", "properties": {}, "additionalProperties": False},
    gate="read",
)
async def tool_rtk_status(_args: Dict[str, Any], _caller: Any) -> str:
    """Read-only RTK status tool."""
    data = await asyncio.to_thread(rtk_ops.collect_status)
    return json.dumps(data, indent=2)


@plugin.tool(
    "rtk_setup",
    "1-click install of rtk-ai/rtk (if missing) and hook wiring across all detected harnesses (or selected harnesses).",
    {
        "type": "object",
        "properties": {
            "harnesses": {"type": "array", "items": {"type": "string", "enum": list(rtk_ops.ALL_HARNESSES)}},
            "upgrade": {"type": "boolean"},
        },
        "additionalProperties": False,
    },
    gate="inbox",
)
async def tool_rtk_setup(args: Dict[str, Any], _caller: Any) -> str:
    """Install RTK and connect harnesses."""
    harnesses = args.get("harnesses") if isinstance(args, dict) else None
    upgrade = bool(args.get("upgrade", False)) if isinstance(args, dict) else False
    result = await asyncio.to_thread(rtk_ops.one_click_setup, harnesses, upgrade=upgrade)
    return json.dumps(result, indent=2)


if __name__ == "__main__":
    asyncio.run(plugin.serve())
