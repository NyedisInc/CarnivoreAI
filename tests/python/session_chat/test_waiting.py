
from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core.app_alerts import service as alert_service
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.session_chat import alerts as chat_alerts, states, waiting
from src.core.session_chat.ports import ChatRefused, Target
from src.core.session_chat.service import ChatService, public_row
from src.core.timeline import gate
from tests.python.session_chat.chat_helpers import SESSION, FakeHost, MemoryStore, Transcript, CONV_A, feed_for

import src.core.session_delivery.one_shot  # noqa: F401

HOUR = waiting.WAIT_LIMIT_SECONDS


class Clock:

    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


class FakeAlerts:

    def __init__(self) -> None:
        self.raised: List[Any] = []
        self.withdrawn: List[str] = []
        self.open: set = set()

    async def raise_waiting(self, row_id: str, session_uuid: str, label: Any) -> bool:
        self.raised.append((row_id, session_uuid, label))
        self.open.add(row_id)
        return True

    async def is_open(self, row_id: str) -> bool:
        return row_id in self.open

    async def withdraw(self, row_id: str) -> bool:
        self.withdrawn.append(row_id)
        self.open.discard(row_id)
        return True

    async def withdraw_stale(self, ids: Any) -> None:
        for row_id in sorted(self.open - set(ids)):
            await self.withdraw(row_id)


class World:

    def __init__(self, folder: Path, store: Any = None, clock: Any = None) -> None:
        self.transcript = Transcript(folder, CONV_A)
        self.transcript.human("an older prompt")
        self.transcript.reply("an older answer")
        self.store, self.host, self.notified = store or MemoryStore(), FakeHost(), []
        self.clock, self.alerts = clock or Clock(), FakeAlerts()
        self.service = ChatService(self.store, feed_for(self.transcript), self.host, self.notified.append, clock=self.clock, alerts=self.alerts)
        self.woken: List[str] = []
        self.service.outbox.wake = self.woken.append

    async def queue(self, text: str = "hello") -> dict:
        row = await self.service.send(SESSION, text)
        return self.store.update(row["id"], created_at=self.clock.now) or row

    def age(self, seconds: float) -> None:
        self.clock.now += seconds

    def row(self, row_id: str) -> Any:
        return self.store.get(row_id)

    @property
    def sent(self) -> List[str]:
        return self.host.adapter.sent


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    return World(tmp_path)


def test_a_message_just_under_an_hour_old_still_sends(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR - 1)
        await world.service.drain(SESSION)
        return world.row(row["id"])
    assert asyncio.run(go())["state"] == states.SUBMITTED and world.sent == ["hello"] and world.alerts.raised == []


def test_a_message_an_hour_old_is_held_asking_and_not_pasted(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR)
        await world.service.drain(SESSION)
        await world.service.drain(SESSION)
        return world.row(row["id"])
    row = asyncio.run(go())
    assert (row["state"], row["reason"]) == (states.QUEUED, waiting.HOLD_AWAITING_OK) and world.sent == []
    assert world.alerts.raised == [(row["id"], SESSION, "pizza")] and "hello" not in repr(world.alerts.raised)
    assert SESSION in world.notified


def test_an_asleep_session_is_not_woken_for_an_expired_message(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        world.age(HOUR + 5)
        await world.service.drain(SESSION)
        asked = list(world.host.woken)
        await world.service.send_now(row["id"])
        await world.service.drain(SESSION)
        return asked, world.row(row["id"])
    asked, row = asyncio.run(go())
    assert asked == [] and world.host.woken == [SESSION] and world.sent == ["hello"] and row["state"] == states.SUBMITTED


def test_the_age_is_checked_again_right_before_the_wake(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        world.age(HOUR - 1)
        real = world.service.sender._asking_owner

        async def late(session_uuid: str) -> bool:
            result = await real(session_uuid)
            world.age(2)
            return result
        world.service.sender._asking_owner = late
        await world.service.drain(SESSION)
        return world.row(row["id"])
    row = asyncio.run(go())
    assert world.host.woken == [] and world.sent == [] and row["reason"] == waiting.HOLD_AWAITING_OK


def test_the_age_is_checked_again_right_before_the_claim(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR - 1)
        real = world.service.sender._target_or_hold

        async def late(*args: Any, **kwargs: Any) -> Any:
            found = await real(*args, **kwargs)
            world.age(2)
            return found
        world.service.sender._target_or_hold = late
        await world.service.drain(SESSION)
        return world.row(row["id"])
    row = asyncio.run(go())
    assert world.sent == [] and row["state"] == states.QUEUED and row["reason"] == waiting.HOLD_AWAITING_OK


def test_start_marks_what_expired_while_the_app_was_off_and_sends_nothing(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(5 * HOUR)
        fresh = World(world.transcript.path.parent, store=world.store, clock=world.clock)
        await fresh.service.start()
        await fresh.service.drain(SESSION)
        return fresh, world.row(row["id"])
    fresh, row = asyncio.run(go())
    assert row["reason"] == waiting.HOLD_AWAITING_OK and fresh.sent == [] and [r[0] for r in fresh.alerts.raised] == [row["id"]]


def test_a_pane_hold_that_clears_does_not_send_an_expired_message(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.store.update(row["id"], reason="input_box_busy")
        world.age(2 * HOUR)
        world.service.kick(SESSION, edge=True)
        await asyncio.sleep(0.05)
        await world.service.drain(SESSION)
        return world.row(row["id"])
    row = asyncio.run(go())
    assert SESSION in world.woken and world.sent == [] and row["reason"] == waiting.HOLD_AWAITING_OK


def test_send_now_restarts_the_clock_and_sends_exactly_once(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 30)
        await world.service.drain(SESSION)
        sent_now = await world.service.send_now(row["id"])
        await world.service.drain(SESSION)
        again = await world.service.send_now(row["id"])
        await world.service.drain(SESSION)
        return sent_now, again, world.row(row["id"])
    sent_now, again, row = asyncio.run(go())
    assert sent_now["reason"] is None and "queued_at" not in sent_now
    assert world.sent == ["hello"] and row["state"] == states.SUBMITTED and again["state"] == states.SUBMITTED
    assert world.alerts.withdrawn == [row["id"]] and row["created_at"] < world.clock.now


def test_a_released_message_that_waits_again_asks_again_after_another_hour(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        await world.service.send_now(row["id"])
        world.age(HOUR - 10)
        early = await world.service.waiting.mark_expired(None)
        world.age(20)
        late = await world.service.waiting.mark_expired(None)
        return early, [r["id"] for r in late] == [row["id"]]
    assert asyncio.run(go()) == ([], True)


def test_drop_never_pastes_and_is_idempotent(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        dropped = await world.service.drop(row["id"])
        await world.service.drain(SESSION)
        again = await world.service.drop(row["id"])
        with pytest.raises(ChatRefused) as refused:
            await world.service.send_now(row["id"])
        return dropped, again, refused.value.code
    dropped, again, code = asyncio.run(go())
    assert (dropped["state"], dropped["reason"], dropped["body"]) == (states.SUPERSEDED, waiting.REASON_DROPPED, "hello") and again["id"] == dropped["id"]
    assert world.sent == [] and world.alerts.withdrawn == [dropped["id"]] and code == "row_dropped"


def test_a_row_being_pasted_cannot_be_dropped_and_a_dropped_row_cannot_be_claimed(world: World) -> None:
    async def go() -> Any:
        first, second = await world.queue("one"), await world.queue("two")
        claimed = await world.service.outbox.claim([first["id"]])
        with pytest.raises(ChatRefused) as refused:
            await world.service.drop(first["id"])
        dropped = await world.service.drop(second["id"])
        late = await world.service.outbox.claim([second["id"]])
        return claimed, refused.value.code, world.row(first["id"])["state"], dropped["state"], late
    claimed, code, first_state, dropped_state, late = asyncio.run(go())
    assert claimed and code == "being_sent" and first_state == states.SENDING and dropped_state == states.SUPERSEDED and late == []


def test_a_row_past_waiting_cannot_be_dropped_or_sent_now_by_mistake(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        await world.service.drain(SESSION)
        on_its_way = await world.service.send_now(row["id"])
        with pytest.raises(ChatRefused) as refused:
            await world.service.drop(row["id"])
        failed = await world.queue("two")
        world.store.update(failed["id"], state=states.FAILED)
        with pytest.raises(ChatRefused) as other:
            await world.service.send_now(failed["id"])
        return on_its_way["state"], refused.value.code, other.value.code
    assert asyncio.run(go()) == (states.SUBMITTED, "not_waiting", "not_waiting") and world.sent == ["hello"]


def test_two_tabs_pressing_at_once_send_one_message_once(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        await asyncio.gather(world.service.send_now(row["id"]), world.service.send_now(row["id"]))
        await asyncio.gather(world.service.drain(SESSION), world.service.drain(SESSION))
        other = await world.queue("two")
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        results = await asyncio.gather(world.service.drop(other["id"]), world.service.send_now(other["id"]), return_exceptions=True)
        return world.row(row["id"]), world.row(other["id"]), results
    first, second, results = asyncio.run(go())
    assert world.sent.count("hello") == 1 and first["state"] == states.SUBMITTED
    assert second["state"] in (states.SUPERSEDED, states.QUEUED) and "two" not in world.sent[1:2] and any(not isinstance(r, Exception) for r in results)


def test_rows_behind_an_expired_one_wait_behind_it_and_say_why(world: World) -> None:
    async def go() -> Any:
        old = await world.queue("old")
        world.age(HOUR + 1)
        newer = await world.queue("newer")
        await world.service.drain(SESSION)
        held = (world.row(old["id"])["reason"], world.row(newer["id"])["reason"], list(world.sent))
        await world.service.drop(old["id"])
        await world.service.drain(SESSION)
        return held, world.row(newer["id"])["state"]
    held, final = asyncio.run(go())
    assert held == (waiting.HOLD_AWAITING_OK, waiting.HOLD_BEHIND_WAITING, []) and final == states.SUBMITTED and world.sent == ["newer"]


def test_a_released_head_goes_first_and_an_older_clock_behind_it_asks(world: World) -> None:
    async def go() -> Any:
        head, behind = await world.queue("head"), await world.queue("behind")
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        await world.service.send_now(head["id"])
        await world.service.drain(SESSION)
        return world.row(head["id"])["state"], world.row(behind["id"])["reason"]
    assert asyncio.run(go()) == (states.SUBMITTED, waiting.HOLD_AWAITING_OK) and world.sent == ["head"]


def test_only_queued_rows_count_toward_the_hour(world: World) -> None:
    async def go() -> Any:
        ids = []
        for state in (states.SENDING, states.SUBMITTED, states.HELD_BY_CLAUDE, states.UNCERTAIN, states.DELIVERED):
            row = await world.queue(state)
            world.store.update(row["id"], state=state)
            ids.append(row["id"])
        world.age(10 * HOUR)
        marked = await world.service.waiting.mark_expired(None)
        return marked, [world.row(i)["reason"] for i in ids]
    marked, reasons = asyncio.run(go())
    assert marked == [] and reasons == [None] * 5 and world.alerts.raised == []


def test_the_clock_set_back_makes_a_row_younger_and_set_forward_makes_it_ask(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(-HOUR * 5)
        back = await world.service.waiting.mark_expired(None)
        world.age(HOUR * 5 + HOUR)
        forward = await world.service.waiting.mark_expired(None)
        return back, forward, row["id"]
    back, forward, row_id = asyncio.run(go())
    assert back == [] and [r["id"] for r in forward] == [row_id]


def test_the_timer_is_one_scheduled_wake_and_sweeps_what_expired(world: World) -> None:
    async def go() -> Any:
        assert not world.service.expiry.pending()
        await world.service.expiry.rearm()
        none_armed = world.service.expiry.pending()
        row = await world.queue()
        await world.service.expiry.rearm()
        for _ in range(50):
            if world.service.expiry.pending():
                break
            await asyncio.sleep(0.01)
        armed = world.service.expiry.pending()
        world.age(HOUR + 1)
        marked = await world.service.expiry.sweep()
        return none_armed, armed, [r["id"] for r in marked] == [row["id"]], world.service.expiry.pending()
    assert asyncio.run(go()) == (False, True, True, False)


def test_two_overlapping_arms_leave_one_timer_and_no_orphan(world: World) -> None:
    async def go() -> Any:
        await world.queue()
        timer = world.service.expiry
        real = timer._waiting.next_expiry
        gate_open = asyncio.Event()

        async def slow() -> Any:
            await gate_open.wait()
            return await real()

        timer._waiting.next_expiry = slow  # type: ignore[method-assign]
        loop = asyncio.get_running_loop()
        made: List[Any] = []
        original = loop.call_later

        def spy(*args: Any, **kwargs: Any) -> Any:
            handle = original(*args, **kwargs)
            made.append(handle)
            return handle

        loop.call_later = spy  # type: ignore[method-assign]
        try:
            first, second = asyncio.ensure_future(timer.rearm()), asyncio.ensure_future(timer.rearm())
            await asyncio.sleep(0)
            gate_open.set()
            await asyncio.gather(first, second)
        finally:
            loop.call_later = original  # type: ignore[method-assign]
        live = [h for h in made if not h.cancelled()]
        timer._handle and timer._handle.cancel()
        return len(live)
    assert asyncio.run(go()) == 1


def test_drop_and_send_now_answer_chat_off_while_the_feature_is_off(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def go() -> Any:
        row = await world.queue()
        monkeypatch.setattr(gate, "switch_on", lambda: False)
        codes = []
        for call in (world.service.drop, world.service.send_now):
            with pytest.raises(ChatRefused) as refused:
                await call(row["id"])
            codes.append(refused.value.code)
        return codes
    assert asyncio.run(go()) == ["chat_off", "chat_off"]


def test_public_row_carries_when_the_clock_started(world: World) -> None:
    async def go() -> Any:
        return public_row(await world.queue())
    assert "queued_at" not in asyncio.run(go())


def test_a_restart_raises_no_second_alert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    toasts: List[Any] = []
    alert_service.configure(db_path_for(state), lambda frame: None)
    alert_service.on_raised(toasts.append)

    def alerts_open() -> dict:
        return {a["key"]: a for a in alert_service.list_view(db_path_for(state), include_closed=False, limit=50)["alerts"]}
    try:
        world = World(tmp_path / "w")
    except FileNotFoundError:
        (tmp_path / "w").mkdir()
        world = World(tmp_path / "w")
    world.service.waiting.alerts = chat_alerts
    world.service.sender.waiting.alerts = chat_alerts

    async def go() -> Any:
        row = await world.queue("a secret sentence")
        world.age(2 * HOUR)
        await world.service.drain(SESSION)
        first = dict(alerts_open())
        restarted = World(tmp_path / "w", store=world.store, clock=world.clock)
        restarted.service.waiting.alerts = chat_alerts
        await restarted.service.start()
        await restarted.service.drain(SESSION)
        second = dict(alerts_open())
        await restarted.service.drop(row["id"])
        return row, first, second, alerts_open()
    row, first, second, last = asyncio.run(go())
    alert_service.configure(None, None)
    key = chat_alerts.key_of(row["id"])
    assert list(first) == [key] and list(second) == [key] and last == {} and len(toasts) == 1
    assert first[key]["count"] == 1 and second[key]["count"] == 1, "a restart bumped the open alert's count"
    flat = repr(first[key])
    assert "secret" not in flat and f"#chat/{SESSION}" in flat


COLUMNS_AT_SCHEMA_4 = ("seq", "id", "session_uuid", "body", "state", "reason", "offer", "stop_kind", "conv", "after", "after_serial", "sent_at_pos", "ids",
                        "queue_event", "bound_event", "bound_offset", "turn", "replaces", "created_at", "updated_at", "attempts", "post_mark", "pasted_at", "client_id")


def _store(folder: Path, migrations: Any = None, clock: Any = None) -> Any:
    from src.plugins.sdk import CplugStorage, StorageSpec
    from src.plugins.sessionchat.store import MIGRATIONS, ChatStore

    kwargs = {} if clock is None else {"clock": clock}
    return ChatStore(CplugStorage(folder, StorageSpec(db="sessionchat.db", migrations=MIGRATIONS if migrations is None else migrations)), **kwargs)


def test_the_real_store_reads_queued_rows_and_the_asking_ones(tmp_path: Path) -> None:
    moment = [1000.0]
    store = _store(tmp_path / "cplugs" / "sessionchat", clock=lambda: moment[0])
    base = {"session_uuid": SESSION, "state": states.QUEUED, "ids": "[]", "after": 0}
    store.insert({**base, "id": "cr_old", "body": "a"})
    store.insert({**base, "id": "cr_other", "body": "b", "session_uuid": "other"})
    store.insert({**base, "id": "cr_young", "body": "c"})
    assert [r["id"] for r in store.queued(SESSION)] == ["cr_old", "cr_young"] and len(store.queued()) == 3
    assert store.set_status(["cr_old"], states.QUEUED, reason="asking", only_from=(states.QUEUED,)) == ["cr_old"]
    assert [r["id"] for r in store.awaiting("asking")] == ["cr_old"]
    store.update("cr_young", state=states.SUBMITTED)
    assert store.set_status(["cr_young"], states.QUEUED, reason=None, only_from=(states.QUEUED,)) == []
    assert [r["id"] for r in store.queued()] == ["cr_old", "cr_other"]


def test_the_schema_is_the_one_older_builds_know(tmp_path: Path) -> None:
    from src.plugins.sessionchat.store import MIGRATIONS
    from src.core.session_chat.ports import ROW_FIELDS

    assert len(MIGRATIONS) == 4 and set(ROW_FIELDS) == set(COLUMNS_AT_SCHEMA_4)
    folder = tmp_path / "cplugs" / "sessionchat"
    new_build = _store(folder)
    new_build.insert({"id": "cr_1", "session_uuid": SESSION, "body": "kept", "state": states.QUEUED, "ids": "[]", "after": 0})
    with closing(sqlite3.connect(folder / "sessionchat.db")) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        assert [r[1] for r in conn.execute("PRAGMA table_info(chat_rows)")] == list(COLUMNS_AT_SCHEMA_4)
    old_build = _store(folder, migrations=MIGRATIONS[:4])
    assert [r["body"] for r in old_build.queued(SESSION)] == ["kept"]
    old_build.insert({"id": "cr_2", "session_uuid": SESSION, "body": "written by the old build", "state": states.QUEUED, "ids": "[]", "after": 0})
    assert [r["id"] for r in _store(folder).queued(SESSION)] == ["cr_1", "cr_2"]


def test_the_new_code_opens_a_version_4_database_and_leaves_it_at_4(tmp_path: Path) -> None:
    from src.plugins.sessionchat.store import MIGRATIONS

    folder = tmp_path / "cplugs" / "sessionchat"
    older = _store(folder, migrations=MIGRATIONS[:4])
    older.insert({"id": "cr_old", "session_uuid": SESSION, "body": "from before", "state": states.QUEUED, "ids": "[]", "after": 0})
    fresh = _store(folder)
    assert [r["body"] for r in fresh.queued(SESSION)] == ["from before"]
    fresh.insert({"id": "cr_new", "session_uuid": SESSION, "body": "after", "state": states.QUEUED, "ids": "[]", "after": 0})
    with closing(sqlite3.connect(folder / "sessionchat.db")) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4


def test_a_sweep_that_chose_a_row_before_send_now_never_marks_it_after(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 5)
        store = world.service.waiting._store
        read_done, go_on = threading.Event(), threading.Event()
        real = store.set_status

        def slow(row_ids: Any, status: Any, **kwargs: Any) -> Any:
            if kwargs.get("reason") == waiting.HOLD_AWAITING_OK:
                read_done.set()
                go_on.wait(5)
            return real(row_ids, status, **kwargs)
        store.set_status = slow  # type: ignore[method-assign]
        sweep = asyncio.ensure_future(world.service.waiting.mark_expired(None))
        while not read_done.is_set():
            await asyncio.sleep(0.01)
        release = asyncio.ensure_future(world.service.waiting.release(row["id"]))
        await asyncio.sleep(0.05)
        go_on.set()
        await asyncio.gather(sweep, release)
        return world.row(row["id"])
    final = asyncio.run(go())
    assert final["reason"] is None, "a sweep marked the row after the owner pressed send now"


def test_send_now_clock_lives_in_memory_and_the_timer_follows_it(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.waiting.mark_expired(None)
        await world.service.waiting.release(row["id"])
        pressed = world.clock.now
        nxt = await world.service.waiting.next_expiry()
        held = dict(world.service.waiting._since)
        await world.service.drop(row["id"])
        await world.service.waiting.next_expiry()
        return pressed, nxt, held, dict(world.service.waiting._since)
    pressed, nxt, held, after = asyncio.run(go())
    assert nxt == pressed + HOUR and list(held.values()) == [pressed] and after == {}


def test_a_row_that_left_the_queue_takes_its_clock_with_it(world: World) -> None:
    async def go() -> Any:
        row = await world.queue()
        await world.service.waiting.release(row["id"])
        await world.service.drain(SESSION)
        await world.service.waiting.next_expiry()
        return world.service.waiting._since
    assert asyncio.run(go()) == {}


def test_send_now_then_restart_asks_again_and_sends_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    world = World(tmp_path)

    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 30)
        await world.service.drain(SESSION)
        await world.service.send_now(row["id"])
        restarted = World(tmp_path, store=world.store, clock=world.clock)
        await restarted.service.start()
        await restarted.service.drain(SESSION)
        return restarted.row(row["id"]), restarted.sent, restarted.alerts.raised
    row, sent, raised = asyncio.run(go())
    assert row["state"] == states.QUEUED and row["reason"] == waiting.HOLD_AWAITING_OK and sent == [] and len(raised) == 1


