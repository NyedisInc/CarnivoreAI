
from __future__ import annotations

import itertools
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import AbstractSet, Any, Dict, List, Optional, Sequence, Tuple

from src.core.session_chat import states
from src.core.session_chat.live import TimelineFeed
from src.core.session_chat.ports import ROW_FIELDS, Row, Subject, Target
from src.core.session_delivery import port
from src.core.session_one_shot_gate import OneShotRefused
from tests.python.timeline.fold_fixtures import at

SESSION = "5e550000-0000-4000-9000-0000000000aa"
CONV_A = "a1000000-0000-4000-9000-000000000000"
CONV_B = "b2000000-0000-4000-9000-000000000000"
FOLDER = "/work/example"
STAMP_BASE: float = time.time() + 7 * 86400
STALE_T: str = at(5)


class Transcript:

    def __init__(self, folder: Path, conv: str) -> None:
        self.conv, self.path = conv, folder / f"{conv}.jsonl"
        self.path.write_bytes(b"")
        self._ids, self._second = itertools.count(1), itertools.count(1)

    def add(self, *records: Dict[str, Any]) -> int:
        with self.path.open("ab") as handle:
            for record in records:
                full = {"uuid": f"{self.conv[:2]}-{next(self._ids):05d}", "sessionId": self.conv, "isSidechain": False, **record}
                handle.write(json.dumps(full).encode() + b"\n")
        return self.path.stat().st_size

    def now(self) -> str:
        return datetime.fromtimestamp(STAMP_BASE + next(self._second), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def human(self, text: str, stamp: Optional[str] = None) -> int:
        return self.add({"type": "user", "timestamp": stamp or self.now(), "message": {"role": "user", "content": text},
                         "origin": {"kind": "human"}, "promptSource": "typed"})

    def channel(self, text: str) -> int:
        return self.add({"type": "user", "timestamp": self.now(), "message": {"role": "user", "content": text},
                         "origin": {"kind": "channel"}, "promptSource": "system", "isMeta": True})

    def queue(self, op: str, content: Optional[str] = None) -> int:
        record: Dict[str, Any] = {"type": "queue-operation", "operation": op, "timestamp": self.now()}
        if content is not None:
            record["content"] = content
        return self.add(record)

    def reply(self, text: str = "ok") -> int:
        return self.add({"type": "assistant", "timestamp": self.now(), "message": {
            "id": f"m{next(self._ids)}", "model": "m", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}})

    def working_reply(self, text: str = "on it") -> int:
        return self.add({"type": "assistant", "timestamp": self.now(), "message": {
            "id": f"m{next(self._ids)}", "model": "m", "stop_reason": "tool_use", "content": [{"type": "text", "text": text}]}})

    def turn_duration(self) -> int:
        return self.add({"type": "system", "subtype": "turn_duration", "timestamp": self.now(), "durationMs": 1500, "messageCount": 2})

    def continued_in(self, conv: str) -> int:
        return self.add({"type": "continued-in", "timestamp": self.now(), "continuedInSessionId": conv})


class MemoryStore:

    def __init__(self) -> None:
        self.rows: Dict[str, Row] = {}
        self._seq = itertools.count(1)

    def insert(self, row: Row) -> Row:
        base = {name: None for name in ROW_FIELDS}
        stored = {**base, "ids": "[]", "after": 0, "attempts": 0, **row, "seq": next(self._seq),
                  "created_at": time.time(), "updated_at": time.time()}
        self.rows[stored["id"]] = stored
        return dict(stored)

    def insert_once(self, row: Row) -> Tuple[Row, bool]:
        for held in self.rows.values():
            if row.get("client_id") is not None and held["session_uuid"] == row["session_uuid"] and held["client_id"] == row["client_id"]:
                return dict(held), False
        return self.insert(row), True

    def get(self, row_id: str) -> Optional[Row]:
        return dict(self.rows[row_id]) if row_id in self.rows else None

    def update(self, row_id: str, **fields: Any) -> Optional[Row]:
        if row_id not in self.rows:
            return None
        self.rows[row_id].update(fields)
        return dict(self.rows[row_id])

    def for_session(self, session_uuid: str, states_in: Optional[AbstractSet[str]] = None) -> List[Row]:
        found = [r for r in self.rows.values() if r["session_uuid"] == session_uuid and (states_in is None or r["state"] in states_in)]
        return [dict(r) for r in sorted(found, key=lambda r: r["seq"])]

    def recent(self, session_uuid: str, limit: int) -> List[Row]:
        return self.for_session(session_uuid)[-limit:]

    def pending(self, session_uuid: str) -> List[Row]:
        return self.for_session(session_uuid, frozenset({states.QUEUED}))

    def claimed_events(self, session_uuid: str) -> AbstractSet[str]:
        return {e for r in self.rows.values() if r["session_uuid"] == session_uuid for e in (r["queue_event"], r["bound_event"]) if e}

    def set_status(self, row_ids: Sequence[str], status: str, *, reason: Optional[str] = None, batch_id: Optional[str] = None,
                   only_from: Sequence[str] = (), unless_reason: Sequence[str] = ()) -> List[str]:
        state = states.QUEUED if status == "held" else status
        guard = {states.QUEUED if s == "held" else s for s in only_from}
        moved = [i for i in row_ids if i in self.rows and (not guard or self.rows[i]["state"] in guard)
                 and self.rows[i]["reason"] not in unless_reason]
        for row_id in moved:
            self.rows[row_id].update(state=state, reason=reason)
        return moved

    def supersede_and_insert(self, old_id: str, only_from: Sequence[str], reason: str, row: Row) -> Optional[Row]:
        guard = {states.QUEUED if s == "held" else s for s in only_from}
        if old_id not in self.rows or self.rows[old_id]["state"] not in guard:
            return None
        stored = self.insert(row)
        self.rows[old_id].update(state=states.SUPERSEDED, reason=reason, offer=None)
        return stored

    def sessions_with(self, states_in: AbstractSet[str]) -> List[str]:
        return sorted({r["session_uuid"] for r in self.rows.values() if r["state"] in states_in})

    def awaiting(self, reason: str) -> List[Row]:
        return [dict(r) for r in sorted(self.rows.values(), key=lambda r: r["seq"]) if r["state"] == states.QUEUED and r["reason"] == reason]

    def queued(self, session_uuid: Optional[str] = None) -> List[Row]:
        return [dict(r) for r in sorted(self.rows.values(), key=lambda r: r["seq"]) if r["state"] == states.QUEUED and session_uuid in (None, r["session_uuid"])]


class FakeAdapter:

    name = "tmux"
    outbound_states = frozenset()

    def __init__(self) -> None:
        self.sent: List[str] = []
        self.plan: List[Any] = [None]
        self.on_deliver: Optional[Any] = None
        self.runs_last_check = True

    async def deliver(self, session_id: str, item: port.SessionInput) -> port.Receipt:
        if self.runs_last_check and item.last_check is not None:
            try:
                await item.last_check()
            except OneShotRefused as refusal:
                raise port.DeliveryRefused(self.name, refusal.code, refusal.message, session_id) from refusal
        self.sent.append(item.text)
        if self.on_deliver is not None:
            self.on_deliver()
        step = self.plan.pop(0) if len(self.plan) > 1 else self.plan[0]
        if step is not None:
            raise step
        return port.PositionalReceipt(adapter=self.name, sent_at_pos=None, body_norm=item.text)


class FakeHost:

    def __init__(self) -> None:
        self.adapter = FakeAdapter()
        self.target_now: Optional[Target] = Target("ses_1", asleep=False, dead=False)
        self.family, self.woken, self.box = "claude", [], None
        self.exists: Optional[bool] = True
        self.archived = False
        self.stale_card: Optional[Target] = None

    async def resolve(self, key: str) -> Subject:
        return Subject(SESSION, self.family)

    async def target(self, session_uuid: str) -> Optional[Target]:
        return self.stale_card or self.target_now

    def forget_listing(self) -> None:
        self.stale_card = None

    async def row_state(self, session_uuid: str) -> Optional[str]:
        if self.exists is None:
            return None
        return "missing" if not self.exists else "archived" if self.archived else "listed"

    async def wake(self, session_uuid: str) -> None:
        self.woken.append(session_uuid)
        self.target_now = Target("ses_1", asleep=False, dead=False)

    async def label(self, session_uuid: str) -> Optional[str]:
        return "pizza"

    async def submit_box(self, session_id: str, body: str) -> None:
        raise port.DeliveryRefused("tmux", "send_it_unavailable", "not wired", session_id)

    async def box_holds_body(self, session_id: str, body: str) -> Optional[bool]:
        return self.box


def feed_for(*transcripts: Transcript, conv_of_session: Optional[List[Optional[str]]] = None) -> TimelineFeed:
    by_conv = {t.conv: str(t.path) for t in transcripts}
    current = conv_of_session if conv_of_session is not None else [transcripts[0].conv]

    def read_row(session_uuid: str) -> Any:
        return SimpleNamespace(session_uuid=session_uuid, claude_session_uuid=current[0], working_dir=FOLDER)

    return TimelineFeed(read_row=read_row, locate=lambda conv, folder: by_conv[conv])


def submitted_row(store: MemoryStore, feed: TimelineFeed, body: str, state: str = states.SUBMITTED) -> Row:
    mark = feed.mark(SESSION)
    return store.insert({"id": f"cr_{len(store.rows) + 1}", "session_uuid": SESSION, "body": body, "state": state, "conv": mark.conv,
                         "after": mark.offset, "after_serial": mark.serial, "sent_at_pos": mark.offset, "post_mark": mark.offset})
