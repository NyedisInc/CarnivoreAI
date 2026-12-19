
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from src.core.timeline.context import ExtractContext
from src.core.timeline.extract import extract_line
from src.core.timeline.model import FILE_KEY_MAIN, TimelineEvent

Rec = Dict[str, Any]
CONV = "c0000099-0000-4000-9000-000000000000"


def _stamp(n: int) -> str:
    return f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}.000Z"


class Script:

    def __init__(self, file_key: str = FILE_KEY_MAIN, sidechain: bool = False) -> None:
        self.ctx = ExtractContext(conv=CONV, file_key=file_key)
        self.n = 0
        self.offset = 0
        self.side = sidechain
        self.stamp: Callable[[int], str] = _stamp
        self.copied_head = False

    def feed(self, record: Rec) -> List[TimelineEvent]:
        self.n += 1
        full = {"timestamp": self.stamp(self.n), "isSidechain": self.side, **record}
        raw = json.dumps(full).encode()
        self.offset += len(raw) + 1
        return extract_line(self.ctx, raw, self.offset, copied_head=self.copied_head)

    def user(self, content: Any, **fields: Any) -> List[TimelineEvent]:
        return self.feed({"type": "user", "message": {"role": "user", "content": content}, **fields})

    def human(self, text: str = "fixture words") -> List[TimelineEvent]:
        return self.user(text, origin={"kind": "human"}, promptSource="typed")

    def call(self, name: str, call_id: str, stop: str = "tool_use", **tool_input: Any) -> List[TimelineEvent]:
        return self.feed({"type": "assistant", "message": {"role": "assistant", "model": "m", "id": f"msg_{call_id}",
                                                           "stop_reason": stop, "content": [
                                                               {"type": "tool_use", "id": call_id, "name": name,
                                                                "input": tool_input}]}})

    def reply(self, text: str = "fixture reply") -> List[TimelineEvent]:
        return self.feed({"type": "assistant", "message": {"role": "assistant", "model": "m", "id": f"msg_r{self.n}",
                                                           "stop_reason": "end_turn",
                                                           "content": [{"type": "text", "text": text}]}})

    def result(self, call_id: str, text: str = "ok", result: Optional[Rec] = None, **fields: Any) -> List[TimelineEvent]:
        extra = {"toolUseResult": result} if result is not None else {}
        return self.user([{"type": "tool_result", "tool_use_id": call_id, "content": text}], **extra, **fields)

    def fork_ref(self, agent: str) -> List[TimelineEvent]:
        raw = json.dumps({"type": "fork-context-ref", "agentId": agent, "parentSessionId": CONV,
                          "parentLastUuid": "u0000000-0000-4000-9000-000000000000", "contextLength": 3}).encode()
        self.offset += len(raw) + 1
        self.written(raw)
        return extract_line(self.ctx, raw, self.offset)

    def written(self, raw: bytes) -> None:
        pass

    def fork_started(self, call_id: str) -> List[TimelineEvent]:
        return self.user([{"type": "tool_result", "tool_use_id": call_id, "content": [{"type": "text", "text": "Fork started"}]},
                          {"type": "text", "text": "fixture fork directive"}])

    def queue(self, op: str, content: Optional[str] = None) -> List[TimelineEvent]:
        return self.feed({"type": "queue-operation", "operation": op, **({"content": content} if content else {})})


def notice(task: str, status: str = "completed", extra: str = "", tool_use: str = "") -> str:
    tool = f"<tool-use-id>{tool_use}</tool-use-id>" if tool_use else ""
    return f"<task-notification><task-id>{task}</task-id>{tool}<status>{status}</status>{extra}</task-notification>"


def of_kind(events: List[TimelineEvent], kind: str) -> List[TimelineEvent]:
    return [e for e in events if e.kind.value == kind]


def datas(events: List[TimelineEvent], kind: str) -> List[Dict[str, Any]]:
    return [e.data for e in of_kind(events, kind)]
