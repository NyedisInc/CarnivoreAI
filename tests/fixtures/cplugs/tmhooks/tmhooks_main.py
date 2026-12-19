
from __future__ import annotations

from typing import Any, Dict, Optional

from cplug_sdk import Plugin

plugin = Plugin()

BLOCK_WORD = "BLOCK-REVIEW"
OWN_COMMANDS = {"tmhooks greet": "echo hello from tmhooks"}
BLOCK_COMMAND = "echo terminal block from tmhooks"
LAST_STATE: Dict[str, Any] = {}


@plugin.review_guard
async def review_guard(check: Dict[str, Any]) -> Optional[str]:
    if check.get("state_after") != "review":
        return None
    words = [*check.get("texts", []), *check.get("written", []), *check.get("thread", [])]
    return "the item still says BLOCK-REVIEW" if any(BLOCK_WORD in str(w) for w in words) else None


@plugin.command_action("run")
async def run_action(text: str) -> Dict[str, Any]:
    command = OWN_COMMANDS.get(text.strip())
    if command is None:
        return {"notice": "tmhooks does not know that command"}
    return {"run": {"command": command, "working_dir": "~", "label": "tmhooks greet"}}


@plugin.route("start")
async def start(request: Dict[str, Any]) -> Dict[str, Any]:
    answer = await plugin.host.runs.start(command=BLOCK_COMMAND, working_dir="~", label="tmhooks block", view="panel")
    return {"status": 200, "body": {"run_id": answer["run"]["id"]}}


@plugin.route("state")
async def state(request: Dict[str, Any]) -> Dict[str, Any]:
    return {"status": 200, "body": dict(LAST_STATE)}


@plugin.on_event("run.state")
async def run_state(seq: Any, payload: Any) -> None:
    LAST_STATE.clear()
    LAST_STATE.update(payload if isinstance(payload, dict) else {})
