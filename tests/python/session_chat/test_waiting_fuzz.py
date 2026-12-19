
from __future__ import annotations

import asyncio
import os
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pytest

from src.core.session_chat import states, waiting
from src.core.session_chat.ports import ChatRefused, Target, WakeFailed
from src.core.session_chat.service import ChatService
from src.core.session_delivery import port
from src.core.timeline import gate
from tests.python.session_chat.chat_helpers import CONV_A, SESSION, FakeHost, Transcript, feed_for
from tests.python.session_chat.test_waiting import HOUR, Clock, FakeAlerts, _store

SEEDS = os.environ.get("CHAT_FUZZ_SEEDS", "0:30")
FIRST_SEED, LAST_SEED = (int(part) for part in SEEDS.split(":"))
ROW_READ_SECONDS = 0.003
STEPS = 60
LIVENESS_ROUNDS = 200


def is_live(target: Optional[Target]) -> bool:
    return target is not None and not target.asleep and not target.dead


class FuzzRun:

    def __init__(self, tmp_path: Path, seed: int) -> None:
        self.rnd = random.Random(seed)
        self.clock = Clock()
        self.transcript = Transcript(tmp_path, CONV_A)
        self.transcript.human("x")
        self.transcript.reply("y")
        self.store = _store(tmp_path / "db", clock=self.clock)
        self.host = FakeHost()
        self.alerts = FakeAlerts()
        self.svc = ChatService(self.store, feed_for(self.transcript), self.host, lambda uuid: None, clock=self.clock, alerts=self.alerts)
        self.pasted: List[str] = []
        self.dropped: Set[str] = set()
        self.bad: List[Tuple[str, str]] = []
        self.rows: Dict[str, str] = {}
        self._wire_adapter()
        self._wire_claim_judge()
        self._wire_alert_judge()
        self.host.wake = self._wake
        self._wire_slow_reads()

    def _wire_adapter(self) -> None:
        real_deliver = self.host.adapter.deliver

        async def deliver(session_id: str, item: port.SessionInput) -> port.Receipt:
            await asyncio.sleep(self.rnd.random() * 0.004)
            if self.rnd.random() < 0.25:
                raise port.DeliveryRefused("tmux", "input_box_busy", "x", session_id)
            row_id = self.rows[item.text]
            if row_id in self.dropped:
                self.bad.append(("pasted after a drop", row_id))
            receipt = await real_deliver(session_id, item)
            self.pasted.append(item.text)
            return receipt

        self.host.adapter.deliver = deliver

    def _wire_slow_reads(self) -> None:
        real_row_state = self.host.row_state
        real_get = self.store.get

        async def row_state(session_uuid: str) -> Optional[str]:
            await asyncio.sleep(ROW_READ_SECONDS)
            return await real_row_state(session_uuid)

        def get(row_id: str) -> Optional[Dict[str, Any]]:
            time.sleep(ROW_READ_SECONDS)
            return real_get(row_id)

        self.host.row_state = row_state
        self.store.get = get

    def _wire_claim_judge(self) -> None:
        real_claim = self.svc.outbox.claim

        async def claim(ids: Any, **kwargs: Any) -> Any:
            row_id = ids[0]
            archived_and_not_running = self.host.archived and not is_live(self.host.target_now)
            hour_passed = self.clock.now >= self.svc.waiting.expires_at(self.store.get(row_id))
            won = await real_claim(ids, **kwargs)
            if won and archived_and_not_running:
                self.bad.append(("claimed while archived and not running", row_id))
            if won and hour_passed:
                self.bad.append(("claimed an hour past its press", row_id))
            return won

        self.svc.outbox.claim = claim

    def _wire_alert_judge(self) -> None:
        real_raise = self.alerts.raise_waiting

        async def raise_once(row_id: str, session_uuid: str, label: Optional[str]) -> bool:
            if row_id in self.alerts.open:
                self.bad.append(("raised an alert twice", row_id))
            return await real_raise(row_id, session_uuid, label)

        self.alerts.raise_waiting = raise_once

    async def _wake(self, session_uuid: str) -> None:
        await asyncio.sleep(0.003)
        if self.rnd.random() < 0.3:
            raise WakeFailed("n")
        self.host.target_now = Target("ses_1", asleep=False, dead=False)

    async def send(self, index: int) -> None:
        row = self.svc._new_row(SESSION, f"m{index}", replaces=None, client_id=None)
        self.rows[f"m{index}"] = row["id"]
        self.store.insert(row)
        self.svc._wake(SESSION)
        self.svc.expiry.arm()

    async def press(self, name: str, row_id: str) -> None:
        try:
            if name == "now":
                await self.svc.send_now(row_id)
            else:
                await self.svc.drop(row_id)
                self.dropped.add(row_id)
        except ChatRefused:
            pass

    def restart(self) -> List["asyncio.Future[Any]"]:
        self.svc.expiry.stop()
        self.svc.waiting._raised.clear()
        task = asyncio.ensure_future(self.svc.waiting.settle_start())
        self.svc.expiry.arm()
        return [task]

    def answer_submitted(self) -> None:
        for row in self.store.for_session(SESSION, frozenset({states.SUBMITTED})):
            if self.rnd.random() < 0.5:
                self.store.update(row["id"], state=states.ANSWERED)

    async def step(self, index: int, tasks: List["asyncio.Future[Any]"]) -> int:
        choice = self.rnd.random()
        row_ids = [row_id for row_id in self.rows.values() if row_id]
        if choice < 0.2:
            await self.send(index)
            index += 1
        elif choice < 0.5 and row_ids:
            row_id = self.rnd.choice(row_ids)
            for _ in range(self.rnd.choice([1, 2])):
                name = self.rnd.choice(["now", "now", "drop"])
                tasks.append(asyncio.ensure_future(self.press(name, row_id)))
        elif choice < 0.6:
            self.clock.now += self.rnd.choice([50, 1800, HOUR + 1])
        elif choice < 0.7:
            self.host.target_now = Target("ses_1", asleep=True, dead=False)
        elif choice < 0.85:
            self.transcript.reply("ok")
            self.svc.kick(SESSION, edge=True)
        elif choice < 0.87:
            tasks.append(asyncio.ensure_future(self.svc.expiry.sweep()))
        elif choice < 0.95:
            self.host.archived = not self.host.archived
            if self.host.archived and self.rnd.random() < 0.8:
                self.host.target_now = Target("ses_1", asleep=False, dead=True)
            tasks.append(asyncio.ensure_future(self.svc.on_listing_changed(SESSION)))
        else:
            tasks.extend(self.restart())
        self.answer_submitted()
        await asyncio.sleep(self.rnd.random() * 0.006)
        return index

    async def settle(self) -> List[Dict[str, Any]]:
        self.host.archived = False
        self.host.target_now = Target("ses_1", asleep=False, dead=False)
        await self.svc.on_listing_changed(SESSION)
        for _ in range(LIVENESS_ROUNDS):
            open_rows = self.store.for_session(SESSION, frozenset({states.QUEUED, states.SENDING}))
            if not open_rows:
                break
            left = [row for row in open_rows if row["state"] == states.QUEUED]
            for row in self.store.for_session(SESSION, frozenset({states.SUBMITTED})):
                self.store.update(row["id"], state=states.ANSWERED)
            for row in left:
                if row["reason"] == waiting.HOLD_AWAITING_OK:
                    await self.press("now", row["id"])
            self.svc.kick(SESSION, edge=True)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.05)
        self.svc.expiry._cancel()
        self.svc.outbox.close()
        return self.store.pending(SESSION)

    async def run(self) -> List[Dict[str, Any]]:
        index = 0
        tasks: List["asyncio.Future[Any]"] = []
        for _ in range(STEPS):
            index = await self.step(index, tasks)
        await asyncio.gather(*tasks)
        return await self.settle()


@pytest.mark.parametrize("seed", range(FIRST_SEED, LAST_SEED))
def test_random_runs_hold_every_rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    fuzz = FuzzRun(tmp_path, seed)
    left = asyncio.run(fuzz.run())
    still_open = {raised[0] for raised in fuzz.alerts.raised} - set(fuzz.alerts.withdrawn)
    asking = {row["id"] for row in fuzz.store.awaiting(waiting.HOLD_AWAITING_OK)}
    assert not fuzz.bad, fuzz.bad
    assert len(fuzz.pasted) == len(set(fuzz.pasted)), fuzz.pasted
    assert not left, [row["reason"] for row in left]
    assert still_open <= asking, (still_open, asking)
