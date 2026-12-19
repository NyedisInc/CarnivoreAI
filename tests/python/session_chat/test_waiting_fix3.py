
from __future__ import annotations

import asyncio
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core import project_archive, session_store
from src.core.app_alerts import service as alert_service
from src.core.bookmarks import rows as bookmark_rows
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.session_chat import alerts as chat_alerts, states, waiting
from src.core.session_chat.ports import Target
from src.plugins.host import runtime
from src.plugins.sessionchat import CPLUG
from tests.python.session_chat.chat_helpers import SESSION
from tests.python.session_chat.test_waiting import HOUR, World, world  # noqa: F401

ASKING = waiting.HOLD_AWAITING_OK
NOW = "2026-12-16T10:00:00Z"


def _real_alerts(tmp_path: Path) -> tuple:
    state = tmp_path / "alerts"
    state.mkdir()
    ensure_db_migrated(state)
    toasts: List[str] = []
    alert_service.configure(db_path_for(state), lambda frame: None)
    alert_service.on_raised(lambda row: toasts.append(row["key"]))
    return state, db_path_for(state), toasts


@pytest.mark.parametrize("dismissed", [False, True])
def test_n1_a_normal_quit_and_start_raises_the_alert_only_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world: World, dismissed: bool) -> None:  # noqa: F811
    _, db, toasts = _real_alerts(tmp_path)
    monkeypatch.setattr(runtime, "definitions", lambda: [CPLUG])
    world.service.waiting.alerts = chat_alerts

    async def go() -> None:
        await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        current = world
        for _ in range(3):
            if dismissed:
                for alert in alert_service.list_view(db, include_closed=False, limit=50)["alerts"]:
                    alert_service.dismiss(db, alert["id"])
            host = runtime.Host(tmp_path / "state", app=SimpleNamespace(state=SimpleNamespace(sessionchat_service=current.service)))
            host._started.add("sessionchat")
            await host.stop()
            current = World(tmp_path, store=world.store, clock=world.clock)
            current.service.waiting.alerts = chat_alerts
            await current.service.start()
            await asyncio.sleep(0.2)

    try:
        asyncio.run(go())
    finally:
        alert_service.configure(None, None)
    assert len(toasts) == 1, toasts


def test_n1_switching_the_feature_off_still_takes_the_alerts_down(world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from src.core.timeline import gate

    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        await world.service.host_stopped()
        still = set(world.alerts.open)
        monkeypatch.setattr(gate, "switch_on", lambda: False)
        await world.service.host_stopped()
        return row, still

    row, still = asyncio.run(go())
    assert still == {row["id"]} and not world.alerts.open and world.row(row["id"])["reason"] == ASKING


def test_n2_the_start_task_does_not_withdraw_the_alert_of_a_message_whose_hour_ended_meanwhile(world: World) -> None:  # noqa: F811
    async def go() -> None:
        await world.queue("old")
        world.age(HOUR - 5)
        world.store.insert({"id": "cr_b", "session_uuid": "other", "body": "x", "state": states.QUEUED})
        world.store.update("cr_b", created_at=world.clock.now - HOUR + 10)
        world.age(5)
        release = asyncio.Event()

        async def label(uuid: str) -> str:
            if uuid == SESSION:
                await release.wait()
            return uuid

        world.host.label = label
        await world.service.start()
        await asyncio.sleep(0.1)
        world.age(10)
        await world.service.expiry.sweep()
        assert "cr_b" in world.alerts.open
        release.set()
        await asyncio.sleep(0.2)

    asyncio.run(go())
    assert "cr_b" in world.alerts.open


def test_n3_a_store_that_cannot_be_read_is_unknown_not_deleted(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from src.core.session_chat.live import LiveHost

    monkeypatch.setattr(bookmark_rows, "db_path", lambda: tmp_path / "nowhere" / "carnivore.db")
    assert asyncio.run(LiveHost.__new__(LiveHost).row_state("x")) is None

    async def go() -> Any:
        row = await world.queue()
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        world.host.target_now, world.host.exists = None, None
        await world.service.drain(SESSION)
        await world.service.waiting.settle_start()
        return row

    row = asyncio.run(go())
    assert world.row(row["id"])["state"] == states.QUEUED and row["id"] in world.alerts.open


class Stored:

    def __init__(self, tmp_path: Path, world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        state = tmp_path / "db"
        state.mkdir()
        ensure_db_migrated(state)
        self.path, self.world = db_path_for(state), world
        with closing(connect(self.path)) as conn:
            conn.execute("INSERT INTO projects (id, root, raw_path, display_name, source, created_at, updated_at) VALUES (1,'/p','/p','p','user',?,?)", (NOW, NOW))
            conn.execute("INSERT INTO sessions (session_uuid, project_id, lifecycle, working_dir, origin, created_at, updated_at) "
                         "VALUES (?,1,'stopped','/p','created',?,?)", (SESSION, NOW, NOW))
            conn.commit()
        monkeypatch.setattr(bookmark_rows, "db_path", lambda: self.path)

        async def state_of(uuid: str) -> str:
            return bookmark_rows.listing_state(uuid)

        world.host.row_state = state_of

    def run(self, call: Any, *args: Any) -> Any:
        with closing(connect(self.path)) as conn:
            return call(conn, *args)


async def _asking(world: World) -> dict:  # noqa: F811
    await world.service.start()
    row = await world.queue()
    world.age(HOUR + 1)
    await world.service.drain(SESSION)
    assert row["id"] in world.alerts.open
    return row


@pytest.mark.parametrize("how", ["session", "project"])
def test_n4_n6_archive_takes_the_alert_down_at_once_keeps_the_row_and_a_restore_asks_again(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:  # noqa: F811
    stored = Stored(tmp_path, world, monkeypatch)
    archive = (session_store.archive_session, SESSION) if how == "session" else (project_archive.archive_project_and_sessions, 1)
    restore = (session_store.unarchive_session, SESSION) if how == "session" else (project_archive.unarchive_project_and_sessions, 1)

    async def go() -> Any:
        row = await _asking(world)
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        stored.run(*archive)
        await asyncio.sleep(0.1)
        gone = (set(world.alerts.open), world.row(row["id"])["state"])
        await world.service.send_now(row["id"])
        await world.service.drain(SESSION)
        world.age(HOUR + 1)
        await world.service.drain(SESSION)
        held = (world.sent[:], list(world.host.woken), world.row(row["id"])["state"])
        stored.run(*restore)
        await asyncio.sleep(0.1)
        return row, gone, held, set(world.alerts.open), world.row(row["id"])

    row, gone, held, back, after = asyncio.run(go())
    assert gone == (set(), states.QUEUED)
    assert held == ([], [], states.QUEUED)
    assert back == {row["id"]} and after["state"] == states.QUEUED


def test_n4_a_missing_row_ends_the_waiting_messages_and_their_alert_at_once(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    stored = Stored(tmp_path, world, monkeypatch)

    async def go() -> dict:
        row = await _asking(world)
        with closing(connect(stored.path)) as conn:
            conn.execute("DELETE FROM sessions WHERE session_uuid = ?", (SESSION,))
            conn.commit()
        from src.plugins.sdk import session_listing_events

        session_listing_events.publish_changed(SESSION)
        await asyncio.sleep(0.1)
        return row

    row = asyncio.run(go())
    stored_row = world.row(row["id"])
    assert (stored_row["state"], stored_row["reason"]) == (states.FAILED, waiting.FAIL_DELETED) and not world.alerts.open


def test_n4_start_does_not_raise_an_alert_for_an_archived_session(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    stored = Stored(tmp_path, world, monkeypatch)

    async def go() -> Any:
        row = await _asking(world)
        world.host.archived = True
        world.host.target_now = Target("ses_1", asleep=False, dead=True)
        stored.run(session_store.archive_session, SESSION)
        world.service.waiting._raised.clear()
        await world.service.waiting.settle_start()
        return row

    row = asyncio.run(go())
    assert not world.alerts.open and world.row(row["id"])["state"] == states.QUEUED


def test_n5_dropping_never_wakes_an_asleep_session_and_the_rows_behind_ask_for_themselves(world: World) -> None:  # noqa: F811
    async def go() -> Any:
        old = await world.queue("old")
        world.age(1800)
        newer = await world.queue("newer")
        world.age(1801)
        world.host.target_now = Target("ses_1", asleep=True, dead=False)
        await world.service.drain(SESSION)
        await world.service.drop(old["id"])
        await asyncio.sleep(0.1)
        await world.service.drain(SESSION)
        quiet = (list(world.host.woken), world.sent[:], world.row(newer["id"])["reason"], newer["id"] in world.alerts.open)
        await world.service.send_now(newer["id"])
        await asyncio.sleep(0.1)
        await world.service.drain(SESSION)
        return quiet, world.row(newer["id"])

    quiet, newer = asyncio.run(go())
    assert quiet == ([], [], ASKING, True)
    assert world.sent == ["newer"] and world.host.woken == [SESSION] and newer["state"] != states.QUEUED
