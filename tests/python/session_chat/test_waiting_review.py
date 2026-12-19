
from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

import pytest

from src.core.bookmarks.errors import BookmarkError
from src.core.session_chat import receipts, states, waiting
from src.core.session_chat.ports import ChatRefused, Target, WakeFailed
from src.core.session_delivery import port
from src.core.timeline import gate
from tests.python.session_chat.chat_helpers import SESSION
from tests.python.session_chat.test_waiting import HOUR, World, world  # noqa: F401

ASKING = waiting.HOLD_AWAITING_OK


def _changed() -> port.DeliveryRefused:
    return port.DeliveryRefused("tmux", "receiver_instance_changed", "x", "ses_1")


async def _retry_after_wake(world: World, during: Callable[[dict], Awaitable[None]], *, age0: float, wake_fails: bool = False) -> dict:
    row = await world.queue()
    world.age(age0)
    world.host.adapter.plan = [_changed(), None]

    def on_deliver() -> None:
        if len(world.sent) == 1:
            world.host.target_now = Target("ses_1", asleep=True, dead=False)

    world.host.adapter.on_deliver = on_deliver

    async def wake(uuid: str) -> None:
        world.host.woken.append(uuid)
        await during(row)
        if wake_fails:
            raise WakeFailed("no")
        world.host.target_now = Target("ses_1", asleep=False, dead=False)

    world.host.wake = wake
    await world.service.drain(SESSION)
    return row


def test_m1_a_row_that_started_asking_during_a_wake_is_not_pasted_by_the_retry(world: World) -> None:
    async def during(row: dict) -> None:
        world.age(60)
        await world.service.expiry.sweep()

    row = asyncio.run(_retry_after_wake(world, during, age0=HOUR - 30))
    stored = world.row(row["id"])
    assert len(world.sent) == 1 and (stored["state"], stored["reason"]) == (states.QUEUED, ASKING)
    assert row["id"] in world.alerts.open


def test_m2_a_drop_during_the_wake_is_not_brought_back_when_the_wake_fails(world: World) -> None:
    async def during(row: dict) -> None:
        await world.service.drop(row["id"])

    row = asyncio.run(_retry_after_wake(world, during, age0=0, wake_fails=True))
    stored = world.row(row["id"])
    assert (stored["state"], stored["reason"]) == (states.SUPERSEDED, waiting.REASON_DROPPED) and len(world.sent) == 1


def test_m2_a_row_dropped_while_the_session_is_looked_up_is_not_failed_as_deleted(world: World) -> None:
    async def go() -> dict:
        row = await world.queue()
        world.host.target_now = None

        async def gone(_uuid: str) -> str:
            await world.service.drop(row["id"])
            return "missing"

        world.host.row_state = gone
        await world.service.drain(SESSION)
        return world.row(row["id"])

    stored = asyncio.run(go())
    assert (stored["state"], stored["reason"]) == (states.SUPERSEDED, waiting.REASON_DROPPED)


def test_h2_a_deleted_session_ends_its_expired_message_and_takes_the_alert_down(world: World) -> None:
    async def go() -> dict:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        assert row["id"] in world.alerts.open
        world.host.target_now, world.host.exists = None, False
        for _ in range(2):
            await world.service.drain(SESSION)
        return world.row(row["id"])

    stored = asyncio.run(go())
    assert (stored["state"], stored["reason"]) == (states.FAILED, "session_deleted") and not world.alerts.open


def test_h2_every_waiting_row_of_a_deleted_session_ends_not_only_the_first(world: World) -> None:
    async def go() -> list:
        first, second = await world.queue("a"), await world.queue("b")
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        world.host.target_now, world.host.exists = None, False
        await world.service.send_now(first["id"])
        await world.service.drain(SESSION)
        return [world.row(first["id"]), world.row(second["id"])]

    rows = asyncio.run(go())
    assert [r["state"] for r in rows] == [states.FAILED, states.FAILED] and not world.alerts.open


def test_h2_start_ends_the_rows_of_a_session_deleted_while_the_app_was_off(world: World) -> None:
    async def go() -> dict:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        world.host.target_now, world.host.exists = None, False
        await world.service.start()
        await world.service.waiting.settle_start()
        return world.row(row["id"])

    stored = asyncio.run(go())
    assert stored["state"] == states.FAILED and not world.alerts.open


def test_h2_a_session_that_is_only_asleep_or_not_yet_re_adopted_is_never_read_as_deleted(world: World) -> None:
    async def go() -> list:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        world.host.target_now = None
        await world.service.drain(SESSION)
        first = world.row(row["id"])["state"]
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        await world.service.drain(SESSION)
        world.host.exists = None
        await world.service.waiting.settle_start()
        return [first, world.row(row["id"])["state"], world.row(row["id"])["reason"]]

    assert asyncio.run(go()) == [states.QUEUED, states.QUEUED, ASKING] and world.alerts.open and world.host.woken == []


def test_l1_a_second_asking_message_keeps_its_send_now_when_the_session_cannot_be_woken(world: World) -> None:
    async def go() -> dict:
        first, second = await world.queue("a"), await world.queue("b")
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        world.host.target_now = Target("ses_1", asleep=True, dead=False)

        async def wake(_uuid: str) -> None:
            raise WakeFailed("no")

        world.host.wake = wake
        await world.service.send_now(first["id"])
        await world.service.drain(SESSION)
        return world.row(second["id"])

    assert asyncio.run(go())["reason"] == ASKING


def test_m3_switching_the_feature_off_withdraws_the_alerts_and_cancels_the_timer_and_on_restores_both(world: World,
                                                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    async def go() -> tuple:
        await world.service.start()
        asking = await world.queue("asks")
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        later = await world.queue("later")
        await asyncio.sleep(0.05)
        before = (asking["id"] in world.alerts.open, world.service.expiry.pending())
        monkeypatch.setattr(gate, "switch_on", lambda: False)
        await world.service.suspend()
        off = (set(world.alerts.open), world.service.expiry.pending())
        monkeypatch.setattr(gate, "switch_on", lambda: True)
        world.age(HOUR + 1)
        await world.service.resume()
        await asyncio.sleep(0.1)
        return before, off, (asking["id"] in world.alerts.open, world.row(later["id"])["reason"] == ASKING, world.service.expiry.pending())

    before, off, after = asyncio.run(go())
    assert before == (True, True) and off == (set(), False) and after[0] and after[1]


def test_m3_the_plugin_stops_the_service_when_switched_off_and_starts_it_again_when_switched_on() -> None:
    from src.plugins.sessionchat import CPLUG, routes

    assert CPLUG.on_app_stop is routes.ensure_service_on_stop

    calls = []

    class Fake:

        async def host_stopped(self) -> None:
            calls.append("host_stopped")

        async def resume(self) -> None:
            calls.append("resume")

    app = SimpleNamespace(state=SimpleNamespace(sessionchat_service=Fake()))
    asyncio.run(routes.ensure_service_on_stop(app, SimpleNamespace()))
    asyncio.run(routes.ensure_service_on_start(app, SimpleNamespace()))
    assert calls == ["host_stopped", "resume"]


def test_m4_the_start_does_not_wait_for_the_session_names(world: World) -> None:
    async def go() -> tuple:
        for i in range(3):
            world.store.insert({"id": f"cr_{i}", "session_uuid": f"u{i}", "body": "x", "state": states.QUEUED})
        world.age(HOUR + 1)
        release = asyncio.Event()

        async def label(_uuid: str) -> str:
            await release.wait()
            return "n"

        world.host.label = label
        await asyncio.wait_for(world.service.start(), 1.0)
        at_start = len(world.alerts.raised)
        release.set()
        await world.service.waiting.settle_start()
        return at_start, [world.row(f"cr_{i}")["reason"] for i in range(3)], len(world.alerts.open)

    at_start, reasons, opened = asyncio.run(go())
    assert at_start == 0 and reasons == [ASKING] * 3 and opened == 3


def test_m5_a_retired_send_again_copy_takes_its_alert_down(world: World) -> None:
    async def go() -> dict:
        old = await world.queue("twice")
        await world.service.drain(SESSION)
        world.store.update(old["id"], state=states.UNCERTAIN, stop_kind="unknown")
        new = await world.service.send_again(old["id"])
        world.store.update(new["id"], created_at=world.clock.now)
        world.age(HOUR + 1)
        await world.service.waiting.mark_expired(None)
        assert new["id"] in world.alerts.open
        world.transcript.human("twice")
        await world.service.drain(SESSION)
        return world.row(new["id"])

    stored = asyncio.run(go())
    assert stored["state"] == states.SUPERSEDED and not world.alerts.open


def test_m5_a_drop_while_the_name_is_looked_up_leaves_no_alert(world: World) -> None:
    async def go() -> None:
        row = await world.queue()
        world.age(HOUR + 1)

        async def label(_uuid: str) -> str:
            await world.service.drop(row["id"])
            return "x"

        world.host.label = label
        await world.service.drain(SESSION)

    asyncio.run(go())
    assert not world.alerts.open


def test_m6_a_failed_name_lookup_still_raises_the_alert_with_a_fallback_name(world: World) -> None:
    async def go() -> dict:
        row = await world.queue()
        world.age(HOUR + 1)

        async def label(_uuid: str) -> str:
            raise sqlite3.OperationalError("database is locked")

        world.host.label = label
        await world.service.drain(SESSION)
        return row

    row = asyncio.run(go())
    assert [r[0] for r in world.alerts.raised] == [row["id"]] and world.alerts.raised[0][2] is None and SESSION in world.notified


def test_l2_send_now_on_a_row_that_used_its_attempts_sends_it(world: World) -> None:
    async def go() -> dict:
        row = await world.queue()
        world.store.update(row["id"], attempts=20)
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        await world.service.send_now(row["id"])
        await world.service.drain(SESSION)
        return world.row(row["id"])

    stored = asyncio.run(go())
    assert world.sent == ["hello"] and stored["state"] == states.SUBMITTED


def test_l3_the_behind_reason_is_cleared_when_nothing_ahead_asks(world: World) -> None:
    async def go() -> list:
        first = await world.queue("a")
        world.age(HOUR + 1)
        second, third = await world.queue("b"), await world.queue("c")
        await world.service.drain(SESSION)
        assert world.row(third["id"])["reason"] == waiting.HOLD_BEHIND_WAITING
        await world.service.send_now(first["id"])
        await world.service.drain(SESSION)
        return [world.row(second["id"])["reason"], world.row(third["id"])["reason"]]

    reasons = asyncio.run(go())
    assert waiting.HOLD_BEHIND_WAITING not in reasons


def test_l4_a_clock_set_back_after_a_row_asked_does_not_send_it_and_keeps_its_alert(world: World) -> None:
    async def go() -> dict:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        world.age(-120)
        await world.service.drain(SESSION)
        await world.service.waiting.settle_start()
        return world.row(row["id"])

    stored = asyncio.run(go())
    assert world.sent == [] and stored["reason"] == ASKING and stored["id"] in world.alerts.open


def test_every_claim_refuses_a_row_that_asks_the_re_claim_included(world: World) -> None:
    async def go() -> list:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.waiting.mark_expired(None)
        return await world.service.outbox.claim([row["id"]], unless_reason=(ASKING,))

    assert asyncio.run(go()) == []


def test_a_message_under_an_hour_behaves_as_before_through_a_failed_wake_and_a_retry(world: World) -> None:
    async def during(_row: dict) -> None:
        pass

    row = asyncio.run(_retry_after_wake(world, during, age0=10))
    assert len(world.sent) == 2 and world.row(row["id"])["state"] == states.SUBMITTED and not world.alerts.raised


def test_the_real_store_never_moves_a_row_that_asks_when_told_not_to(tmp_path: Any) -> None:
    from tests.python.session_chat.test_waiting import _store

    store = _store(tmp_path)
    for row_id, reason in (("cr_a", ASKING), ("cr_b", None)):
        store.insert({"id": row_id, "session_uuid": SESSION, "body": "x", "state": states.QUEUED, "reason": reason})
    moved = store.set_status(["cr_a", "cr_b"], "held", reason="asleep_waking", only_from=(states.QUEUED,), unless_reason=(ASKING,))
    assert moved == ["cr_b"] and store.get("cr_a")["reason"] == ASKING and store.get("cr_b")["reason"] == "asleep_waking"


def test_listing_state_tells_a_shown_row_an_archived_row_and_no_row_apart_and_a_missing_store_is_unreadable(tmp_path: Any) -> None:
    from src.core.bookmarks import rows

    path = tmp_path / "cloude.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, session_uuid TEXT, archived_at TEXT)")
    conn.executemany("INSERT INTO sessions (session_uuid, archived_at) VALUES (?, ?)", [("live", None), ("gone", "2026-12-16T10:00:00Z")])
    conn.commit()
    conn.close()
    assert [rows.listing_state(u, path) for u in ("live", "gone", "never")] == ["listed", "archived", "missing"]
    with pytest.raises(BookmarkError) as raised:
        rows.listing_state("live", tmp_path / "nothing.db")
    assert raised.value.status == 503
