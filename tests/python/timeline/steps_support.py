
from __future__ import annotations

from typing import Any, Dict, List

from tests.python.timeline.exposure_helpers import CONV, assistant, user

SECRET = "ghp_" + "Zy9X8w7V" * 5


def tu(call_id: str, name: str, **tool_input: Any) -> Dict[str, Any]:
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}


def calls(second: int, *blocks: Dict[str, Any]) -> Dict[str, Any]:
    return assistant(second, list(blocks), msg=f"m{second}")


def answer(second: int, call_id: str, text: Any = "ok", error: bool = False, **tool_use_result: Any) -> Dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": call_id, "content": text, **({"is_error": True} if error else {})}
    return user(second, [block], **({"toolUseResult": tool_use_result} if tool_use_result else {}))


def step_ids(client: Any, url: str, level: int = 3) -> Dict[str, str]:
    page = client.get(url("events"), params={"after": f"{CONV}:main:0:", "level": level, "limit": 500}).json()
    return {e["data"]["tool_use_id"]: e["id"] for e in page["events"] if e["kind"] == "tool_call"}


def result_ids(client: Any, url: str) -> Dict[str, str]:
    page = client.get(url("events"), params={"after": f"{CONV}:main:0:", "level": 3, "limit": 500}).json()
    return {e["data"]["tool_use_id"]: e["id"] for e in page["events"] if e["kind"] == "tool_result"}


def kinds_fixture() -> List[Dict[str, Any]]:
    table = [
        ("r1", "Read", {"file_path": "/work/proj/src/app.py"}), ("e1", "Edit", {"file_path": "/work/proj/src/app.py", "old_string": "a", "new_string": "b"}),
        ("w1", "Write", {"file_path": "/work/proj/README.md", "content": "hello"}), ("b1", "Bash", {"command": "ls -la\necho second line"}),
        ("s1", "Grep", {"pattern": "def main", "path": "/work/proj"}), ("u1", "WebFetch", {"url": "https://example.com/docs/page?token=zzz"}),
        ("a1", "Agent", {"description": "check the tests", "subagent_type": "general-purpose", "prompt": "do it"}),
        ("t1", "mcp__carnivore__task_manager_update", {"item": 42, "state": "working"}),
        ("m1", "mcp__carnivore__crosstalk_send", {"to": "orchestrator", "text": "hi"}),
        ("q1", "AskUserQuestion", {"questions": [{"question": "which way?", "options": []}]}), ("k1", "Skill", {"skill": "sme"}),
        ("o1", "mcp__carnivore__session_events_list", {"target": "x"}),
    ]
    out: List[Dict[str, Any]] = [user(0, "go")]
    for i, (call_id, name, tool_input) in enumerate(table):
        out += [calls(1 + 2 * i, tu(call_id, name, **tool_input)), answer(2 + 2 * i, call_id)]
    return out


def make_token(seed: int = 7, length: int = 40) -> str:
    import random

    pool = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    rng = random.Random(seed)
    return "ghp_" + "".join(rng.choice(pool) for _ in range(length))


def leaks(shown: Any, secret: str, size: int = 8) -> str:
    import json

    text = shown if isinstance(shown, str) else json.dumps(shown, ensure_ascii=False)
    return next((secret[i:i + size] for i in range(len(secret) - size + 1) if secret[i:i + size] in text), "")
