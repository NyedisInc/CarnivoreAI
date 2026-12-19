
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.core.pipeline import contract as C
from src.core.pipeline import inherit, plugin_db
from src.core.timeline import plugin
from src.core.transcript_contract.lines import parse_range

CONV = "c0000077-0000-4000-9000-000000000000"
PARENT = "a0000077-0000-4000-9000-000000000001"
Rec = Dict[str, Any]


class Doc:

    def __init__(self) -> None:
        self.records: List[Rec] = []
        self.n = 0

    def add(self, record: Rec, sid: str, fork: Optional[str] = None) -> Rec:
        self.n += 1
        full = {"timestamp": f"2026-01-01T00:{self.n // 60:02d}:{self.n % 60:02d}.000Z", "isSidechain": False, "sessionId": sid, **record}
        if fork:
            full["forkedFrom"] = {"sessionId": fork, "messageUuid": f"u{self.n}"}
        self.records.append(full)
        return full

    def user(self, content: Any, sid: str, fork: Optional[str] = None, **fields: Any) -> Rec:
        return self.add({"type": "user", "message": {"role": "user", "content": content}, **fields}, sid, fork)

    def human(self, sid: str, fork: Optional[str] = None, text: str = "fixture words") -> Rec:
        return self.user(text, sid, fork, origin={"kind": "human"}, promptSource="typed")

    def call(self, sid: str, name: str, call_id: str, fork: Optional[str] = None, stop: str = "tool_use", **tool_input: Any) -> Rec:
        return self.add({"type": "assistant", "message": {"role": "assistant", "model": "m", "id": f"msg_{call_id}", "stop_reason": stop,
                                                          "content": [{"type": "tool_use", "id": call_id, "name": name, "input": tool_input}]}},
                        sid, fork)

    def result(self, sid: str, call_id: str, fork: Optional[str] = None, result: Optional[Rec] = None, error: bool = False) -> Rec:
        block = {"type": "tool_result", "tool_use_id": call_id, "content": "fixture output", **({"is_error": True} if error else {})}
        return self.user([block], sid, fork, **({"toolUseResult": result} if result is not None else {}))

    def reply(self, sid: str, fork: Optional[str] = None, msg: str = "msg_reply") -> Rec:
        return self.add({"type": "assistant", "message": {"role": "assistant", "model": "m", "id": msg, "stop_reason": "end_turn",
                                                          "content": [{"type": "text", "text": "fixture reply"}]}}, sid, fork)

    def write(self, path: Path) -> bytes:
        data = b"".join(json.dumps(r).encode() + b"\n" for r in self.records)
        path.write_bytes(data)
        return data


def stamp_head(records: List[Rec], head: int, conv: str, fork: bool = False) -> List[Rec]:
    out = []
    for index, record in enumerate(records):
        copied = index < head
        out.append({**record, "sessionId": PARENT if copied and not fork else conv,
                    **({"forkedFrom": {"sessionId": PARENT, "messageUuid": f"u{index}"}} if copied and fork else {})})
    return out


def head_and_own(fork: bool = False) -> Doc:
    doc, sid, src = Doc(), (PARENT if not fork else CONV), (PARENT if fork else None)
    doc.human(sid, src)
    doc.call(sid, "TodoWrite", "tdw", src, todos=[{"content": "a", "status": "pending"}, {"content": "b", "status": "completed"}])
    doc.result(sid, "tdw", src)
    doc.call(sid, "ScheduleWakeup", "tsw", src, delaySeconds=60)
    doc.result(sid, "tsw", src)
    doc.user("fired words", sid, src, isMeta=True, promptSource="scheduled")
    doc.call(sid, "SendMessage", "tsm", src, to="x", message="m")
    doc.result(sid, "tsm", src, result={"success": True})
    doc.call(sid, "Skill", "tsk", src, skill="myskill")
    doc.result(sid, "tsk", src)
    doc.call(sid, "Agent", "tag", src, subagent_type="general-purpose")
    doc.reply(sid, src, msg="msg_head_reply")
    doc.human(CONV, text="own words")
    doc.call(CONV, "TaskCreate", "tcr", subject="s")
    doc.result(CONV, "tcr", result={"task": {"id": "7"}})
    doc.call(CONV, "CronCreate", "tcc", cron="0 9 * * 1")
    doc.result(CONV, "tcc")
    doc.reply(CONV, msg="msg_own_reply")
    return doc


def appended(path: Path, data: bytes, state: Tuple[str, int, int], start: int = 0, stop: Optional[int] = None,
             conv: str = CONV) -> Tuple[C.Appended, Tuple[str, int, int]]:
    rng = parse_range(data[start:stop], start, "claude")
    after = inherit.advance(*state, rng.lines, conv)
    event = C.Appended(conversation_id=conv, family="claude", path=str(path), file_kind="conversation", start=start, end=rng.complete_end,
                       lines=rng.lines, inherited_start=after[1], inherited_end=after[2], lineage=None, trigger="test")
    return event, after


def index_file(state_dir: Path, path: Path, data: bytes, cuts: Sequence[int] = (), conv: str = CONV) -> sqlite3.Connection:
    conn = plugin_db.open_db(state_dir, plugin.TIMELINE)
    state: Tuple[str, int, int] = (C.INHERIT_HEAD, 0, 0)
    start = 0
    for stop in [*cuts, len(data)]:
        event, state = appended(path, data, state, start, stop, conv)
        plugin.TIMELINE.on_events(conn, (event,))
        conn.commit()
        start = event.end
    return conn
