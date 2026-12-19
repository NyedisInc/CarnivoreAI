#!/usr/bin/env python3

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

PAD = "padding text for a long agent file, made up and meaningless. " * 30


class AgentFiles:

    def __init__(self, standin: Any) -> None:
        self.s = standin
        self.where: Dict[str, Path] = {}
        self.clock = 0.0
        self.parent: Dict[str, str] = {}

    def _path(self, agent: str, wf: Optional[str] = None) -> Path:
        if agent not in self.where:
            folder = self.s.transcript().with_suffix("") / "subagents" / (f"workflows/{wf}" if wf else "")
            folder.mkdir(parents=True, exist_ok=True)
            self.where[agent] = folder / f"agent-{agent}.jsonl"
        return self.where[agent]

    def _line(self, agent: str, **record: Any) -> None:
        self.clock = max(time.time(), self.clock + 0.002)
        full = {"parentUuid": None, "isSidechain": True, "agentId": agent, "uuid": str(uuid.uuid4()), "sessionId": self.s.conv, "cwd": self.s.cwd,
                "version": "2.1.283", "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(self.clock)) + f".{int(self.clock % 1 * 1000):03d}Z", **record}
        with self._path(agent).open("ab") as handle:
            handle.write(json.dumps(full).encode() + b"\n")

    def _meta(self, agent: str, call: str, description: str) -> None:
        meta = {"agentType": "general-purpose", "description": description, "toolUseId": call}
        if agent in self.parent:
            meta["parentAgentId"] = self.parent[agent]
        self._path(agent).with_suffix(".meta.json").write_text(json.dumps(meta))

    def _call(self, name: str, call: str, tool_input: Dict[str, Any]) -> Dict[str, Any]:
        self.s.counter += 1
        return {"id": f"msg_ag{self.s.counter}", "role": "assistant", "model": "stand-in", "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "id": call, "name": name, "input": tool_input}]}

    def start(self, agent: str, description: str, wf: Optional[str], background: bool) -> None:
        call = f"toolu_{agent}"
        tool_input = {"description": description, "subagent_type": "general-purpose", "prompt": f"please do this: {description}", **({"run_in_background": True} if background else {})}
        self._path(agent, wf)
        self._meta(agent, call, description)
        self._line(agent, type="user", message={"role": "user", "content": f"please do this: {description}"})
        self.s.append(type="assistant", message=self._call("Agent", call, tool_input))
        if background:
            self.s.append(type="user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": call, "content": f"launched. agentId: {agent}"}]},
                          toolUseResult={"isAsync": True, "agentId": agent, "status": "async_launched"})

    def say(self, agent: str, text: str, final: bool = False) -> None:
        self.s.counter += 1
        self._line(agent, type="assistant", message={"id": f"msg_ag{self.s.counter}", "role": "assistant", "model": "stand-in",
                                                     "stop_reason": "end_turn" if final else None, "content": [{"type": "text", "text": text}]})
        if final:
            self._line(agent, type="system", subtype="turn_duration", isMeta=False, durationMs=1000)

    def tool(self, agent: str, name: str, target: str) -> None:
        call = f"toolu_{agent}_{self.s.counter}"
        key = "command" if name == "Bash" else "file_path"
        self._line(agent, type="assistant", message=self._call(name, call, {key: target}))
        self._line(agent, type="user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": call, "content": "ok, made up"}]})

    def nest(self, parent: str, child: str, description: str) -> None:
        call = f"toolu_{child}"
        self.parent[child] = parent
        self._path(child)
        self._meta(child, call, description)
        self._line(child, type="user", message={"role": "user", "content": f"please do this: {description}"})
        self._line(parent, type="assistant", message=self._call("Agent", call, {"description": description, "subagent_type": "general-purpose", "prompt": description}))

    def end(self, agent: str, text: str) -> None:
        self.say(agent, text, final=True)
        call = f"toolu_{agent}"
        if agent in self.parent:
            self._line(self.parent[agent], type="user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": call, "content": text}]},
                       toolUseResult={"agentId": agent, "status": "completed"})
            return
        if not any(call in line for line in self.s.transcript().read_text().splitlines() if "async_launched" in line):
            self.s.append(type="user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": call, "content": text}]},
                          toolUseResult={"agentId": agent, "status": "completed"})
            self.s.reply("the agent is done")

    def bulk(self, agent: str, pairs: int) -> None:
        path = self._path(agent)
        old = path.read_bytes() if path.exists() else b""
        path.write_bytes(b"")
        for i in range(pairs):
            self._line(agent, type="user", message={"role": "user", "content": f"earlier step {i}: {PAD}"})
            self.s.counter += 1
            self._line(agent, type="assistant", message={"id": f"msg_bulk{i}", "role": "assistant", "model": "stand-in", "stop_reason": "end_turn",
                                                         "content": [{"type": "text", "text": f"earlier answer {i}: {PAD}"}]})
        with path.open("ab") as handle:
            handle.write(old)

    def command(self, rest: str) -> None:
        head, _, text = rest.partition("|")
        words: List[str] = head.split()
        verb, args = words[0], words[1:]
        free = text.strip()
        if verb in ("start", "bg"):
            wf = next((a[3:] for a in args if a.startswith("wf=")), None)
            self.start(args[0], free, wf, background=verb == "bg")
        elif verb == "say":
            self.say(args[0], free)
        elif verb == "tool":
            self.tool(args[0], args[1] if len(args) > 1 else "Read", free)
        elif verb == "nest":
            self.nest(args[0], args[1], free)
        elif verb == "end":
            self.end(args[0], free)
        elif verb == "bulk":
            self.bulk(args[0], int(args[1]))
        elif verb == "wide":
            self.say(args[0], ("wide made up words " * 64)[: int(args[1]) * 1024].ljust(int(args[1]) * 1024, "x"))
