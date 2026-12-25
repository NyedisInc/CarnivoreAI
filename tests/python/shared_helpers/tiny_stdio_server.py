
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = ["echo", "slow", "die", "ask", "about", "grow", *sys.argv[1:]]


def send(message: dict) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def tool(name: str, args: dict, meta: dict) -> str:
    if name == "echo":
        return args["text"]
    if name == "slow":
        if "progressToken" in meta:
            send({"method": "notifications/progress", "params": {"progressToken": meta["progressToken"], "progress": 1}})
        time.sleep(args["seconds"])
        return "slept"
    if name == "die":
        os._exit(3)
    if name == "ask":
        send({"id": "from-helper", "method": "sampling/createMessage", "params": {}})
        return sys.stdin.readline()
    if name == "grow":
        TOOLS.append("grown")
        send({"method": "notifications/tools/list_changed"})
        return "grown"
    return json.dumps({"pid": os.getpid(), "cwd": os.getcwd(), "key": os.environ.get("TINY_KEY"), "names": sorted(os.environ)})


for line in sys.stdin:
    request = json.loads(line)
    number, method, params = request.get("id"), request.get("method"), request.get("params") or {}
    if number is None:
        continue
    if method == "initialize":
        send({"id": number, "result": {"protocolVersion": "2024-11-05", "serverInfo": {"name": "tiny", "version": "1"},
                                       "capabilities": {"tools": {"listChanged": True}, "logging": {}}}})
    elif method == "tools/list":
        send({"id": number, "result": {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in TOOLS]}})
    elif method == "tools/call":
        text = tool(params["name"], params.get("arguments") or {}, params.get("_meta") or {})
        send({"id": number, "result": {"content": [{"type": "text", "text": text}]}})
    else:
        send({"id": number, "result": {}})
