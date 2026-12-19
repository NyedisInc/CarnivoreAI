
from __future__ import annotations

import asyncio
import threading
from typing import Any, Dict, List, Optional, Sequence

from src.core.session_delivery import port
from src.core.session_delivery.outbox import STATUS_HELD, Outbox

KEY = "uuid-1"
CLAIMABLE = ("queued", "held")


class FakeStore:

    def __init__(self, texts: Sequence[str]) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {f"r{i}": {"id": f"r{i}", "text": t, "status": "queued", "reason": None}
                                                for i, t in enumerate(texts)}
        self._lock = threading.Lock()

    def pending_for(self, key: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.rows.values() if r["status"] in CLAIMABLE]

    def set_status(self, row_ids: Sequence[str], status: str, *, reason: Optional[str] = None, batch_id: Optional[str] = None,
                   only_from: Sequence[str] = ()) -> List[str]:
        with self._lock:
            moved = [i for i in row_ids if not only_from or self.rows[i]["status"] in only_from]
            for i in moved:
                self.rows[i].update(status=status, reason=reason)
            return moved


class RecordingAdapter:

    name = "tmux"
    outbound_states = frozenset({"held", "uncertain", "failed"})

    def __init__(self) -> None:
        self.pastes: List[str] = []

    async def deliver(self, session_id: str, item: port.TextInput) -> port.Receipt:
        self.pastes.append(item.text)
        return port.PositionalReceipt("tmux", 0, item.text)


def test_a_dialog_hold_then_the_status_edge_releases_the_batch_exactly_once():
    async def scenario() -> None:
        store, adapter, dialog = FakeStore(["one", "two"]), RecordingAdapter(), {"open": True}

        async def drain(key: str) -> None:
            ids = [r["id"] for r in await asyncio.to_thread(store.pending_for, key)]
            if not ids:
                return
            if dialog["open"]:
                await outbox.hold(ids, "pane_dialog_open")
                return
            await asyncio.sleep(0)
            claimed = await outbox.claim(ids)
            if not claimed:
                return
            outcome = await outbox.send(adapter, key, port.TextInput(" | ".join(store.rows[i]["text"] for i in claimed)))
            await outbox.settle(claimed, "delivered" if outcome is None else outcome[0], reason=None if outcome is None else outcome[1])

        outbox = Outbox(drain, store, sending="sending", claimable=CLAIMABLE)

        outbox.wake(KEY)
        await asyncio.gather(*outbox._tasks.values())
        assert adapter.pastes == [] and {r["status"] for r in store.rows.values()} == {STATUS_HELD}
        assert {r["reason"] for r in store.rows.values()} == {"pane_dialog_open"}

        dialog["open"] = False
        outbox.wake(KEY)
        outbox.wake(KEY)
        await asyncio.gather(drain(KEY), *outbox._tasks.values())
        assert adapter.pastes == ["one | two"], "the batch must go in exactly once"
        assert {r["status"] for r in store.rows.values()} == {"delivered"}

    asyncio.run(scenario())
