
from __future__ import annotations

import sqlite3
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, List, Optional

import pytest

from src.core.app_alerts import constants as K
from src.core.app_alerts import service
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.provider_ledger.login_expiry_alert import LoginExpiryAlerts, Verdict, classify, key_for

NOW = datetime(2020, 6, 15, 12, 0, tzinfo=timezone.utc)


class _Inline:

    def submit(self, fn: Callable[[], None]) -> "Future[None]":
        fn()
        return Future()


@pytest.fixture()
def world(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    frames: List[dict] = []
    service.configure(db_path_for(state), frames.append)
    yield SimpleNamespace(db=db_path_for(state), frames=frames)
    service.configure(None, None)


def _row(account_id: str = "joe", *, left: Optional[timedelta] = timedelta(hours=60), provider: str = "claude",
         state: str = "ok", relayed: bool = False, poke: Any = None, name: str = "joe imc") -> Any:
    return SimpleNamespace(id=account_id, name=name, provider=provider, credential_state=state, relayed=relayed,
                           login_expires_at=None if left is None else NOW + left, poke=poke)


def _watch() -> LoginExpiryAlerts:
    return LoginExpiryAlerts(executor=_Inline(), clock=lambda: NOW)


def _open(world: Any) -> dict:
    return {a["key"]: a for a in service.list_view(world.db, include_closed=False, limit=50)["alerts"]}


def test_three_day_stage_is_a_warning_with_day_text_and_sign_in_link(world):
    _watch().observe([_row(left=timedelta(hours=60))])
    alert = _open(world)[key_for("soon", "joe")]
    assert alert["severity"] == K.SEV_WARN
    assert alert["title_key"] == "app_alert.login_expiring.soon.title"
    assert alert["params"]["days"] == 2 and alert["params"]["name"] == "joe imc"
    assert any(a.get("href") == "#ledger/joe" for a in alert["actions"])


def test_one_day_stage_is_an_error_and_replaces_the_warning(world):
    watch = _watch()
    watch.observe([_row(left=timedelta(hours=60))])
    watch.observe([_row(left=timedelta(hours=20))])
    opened = _open(world)
    assert key_for("soon", "joe") not in opened
    assert opened[key_for("urgent", "joe")]["severity"] == K.SEV_ERROR


def test_outside_the_window_raises_nothing(world):
    _watch().observe([_row(left=timedelta(hours=80))])
    assert _open(world) == {}


def test_repeat_polls_are_silent(world):
    watch = _watch()
    watch.observe([_row()])
    sent = len(world.frames)
    for _ in range(5):
        watch.observe([_row()])
    assert len(world.frames) == sent
    assert _open(world)[key_for("soon", "joe")]["count"] == 1


def test_wording_change_inside_a_stage_updates_once(world):
    watch = _watch()
    watch.observe([_row(left=timedelta(hours=60))])
    watch.observe([_row(left=timedelta(hours=60))])
    watch.observe([_row(left=timedelta(hours=60))])
    watch._clock = lambda: NOW + timedelta(hours=14)
    watch.observe([_row(left=timedelta(hours=60))])
    alert = _open(world)[key_for("soon", "joe")]
    assert alert["params"]["days"] == 1 and alert["count"] == 2


def test_dismissed_three_day_warning_does_not_hide_the_one_day_one(world):
    watch = _watch()
    watch.observe([_row(left=timedelta(hours=60))])
    service.dismiss(world.db, _open(world)[key_for("soon", "joe")]["id"])
    watch.observe([_row(left=timedelta(hours=20))])
    assert key_for("urgent", "joe") in _open(world)


def test_renewed_login_resolves_and_a_later_window_alerts_again(world):
    watch = _watch()
    watch.observe([_row()])
    service.dismiss(world.db, _open(world)[key_for("soon", "joe")]["id"])
    watch.observe([_row(left=timedelta(days=30))])
    assert _open(world) == {}
    watch.observe([_row()])
    assert key_for("soon", "joe") in _open(world)


def test_account_removed_resolves(world):
    watch = _watch()
    watch.observe([_row()])
    watch.observe([])
    assert _open(world) == {}


def test_dead_login_clears_so_the_needs_login_notice_does_not_double(world):
    watch = _watch()
    watch.observe([_row()])
    watch.observe([_row(left=timedelta(seconds=-5))])
    assert _open(world) == {}
    watch.observe([_row(left=timedelta(hours=5), state="refused")])
    assert _open(world) == {}


def test_restart_raises_when_already_inside_the_window_without_duplicating(world):
    _watch().observe([_row()])
    _watch().observe([_row()])
    assert list(_open(world)) == [key_for("soon", "joe")]


def test_restart_resolves_a_stale_alert_and_dismissed_ones_too(world):
    _watch().observe([_row()])
    service.dismiss(world.db, _open(world)[key_for("soon", "joe")]["id"])
    _watch().observe([_row(left=timedelta(days=30))])
    assert _open(world) == {}
    _watch().observe([_row()])
    assert key_for("soon", "joe") in _open(world)


def test_restart_sweeps_alerts_of_accounts_that_vanished(world):
    _watch().observe([_row("gone")])
    _watch().observe([_row("joe", left=timedelta(days=30))])
    assert _open(world) == {}


@pytest.mark.parametrize("row", [
    _row(provider="codex", left=None),
    _row(left=None),
    _row(relayed=True),
    _row(state="unknown"),
])
def test_skipped_rows_raise_nothing(world, row):
    _watch().observe([row])
    assert _open(world) == {}


def test_unknown_row_leaves_an_existing_alert_alone(world):
    watch = _watch()
    watch.observe([_row()])
    watch.observe([_row(state="unknown")])
    assert key_for("soon", "joe") in _open(world)
    _watch().observe([_row(state="unknown")])
    assert key_for("soon", "joe") in _open(world)


def test_failed_store_write_is_retried_on_the_next_poll(world):
    watch = _watch()
    service.configure(None, None)
    watch.observe([_row()])
    service.configure(world.db, world.frames.append)
    watch.observe([_row()])
    assert key_for("soon", "joe") in _open(world)


def test_a_bad_row_never_raises_into_the_poller(world):
    _watch().observe([SimpleNamespace(id="x")])


def test_restart_unknown_then_renewed_resolves_the_old_alert(world):
    _watch().observe([_row()])
    fresh = _watch()
    fresh.observe([_row(state="unknown")])
    assert key_for("soon", "joe") in _open(world)
    fresh.observe([_row(left=timedelta(days=30))])
    assert _open(world) == {}


def test_restart_unknown_then_dead_resolves_the_old_alert(world):
    _watch().observe([_row()])
    fresh = _watch()
    fresh.observe([_row(state="unknown")])
    fresh.observe([_row(left=timedelta(seconds=-5))])
    assert _open(world) == {}


def test_a_clear_resolves_once_not_on_every_poll(world, monkeypatch):
    calls: List[str] = []
    real = service.resolve_checked
    monkeypatch.setattr(service, "resolve_checked", lambda key, **kw: calls.append(key) or real(key, **kw))
    watch = _watch()
    watch.observe([_row(state="unknown")])
    watch.observe([_row(left=timedelta(days=30))])
    sent = len(calls)
    assert sent > 0
    for _ in range(4):
        watch.observe([_row(left=timedelta(days=30))])
    assert len(calls) == sent


def test_one_bad_row_does_not_stop_the_other_accounts(world):
    _watch().observe([SimpleNamespace(id="broken"), _row("ok")])
    assert key_for("soon", "ok") in _open(world)


@pytest.mark.parametrize("hours, title, days", [
    (25, "app_alert.login_expiring.tomorrow.title", 1),
    (47, "app_alert.login_expiring.tomorrow.title", 1),
    (49, "app_alert.login_expiring.soon.title", 2),
    (71, "app_alert.login_expiring.soon.title", 3),
    (72, "app_alert.login_expiring.soon.title", 3),
])
def test_the_words_name_the_nearest_day(world, hours, title, days):
    _watch().observe([_row(left=timedelta(hours=hours))])
    alert = _open(world)[key_for("soon", "joe")]
    assert alert["title_key"] == title and alert["params"]["days"] == days


class _Store:

    def __init__(self, monkeypatch: Any) -> None:
        self.down = False
        self.on_fail: Optional[Callable[[], None]] = None
        real = service.store.resolve

        def resolve(conn: Any, key: str) -> Any:
            if self.down:
                hook, self.on_fail = self.on_fail, None
                if hook is not None:
                    hook()
                raise sqlite3.OperationalError("database is locked")
            return real(conn, key)

        monkeypatch.setattr(service.store, "resolve", resolve)


@pytest.fixture()
def flaky(world, monkeypatch):
    return _Store(monkeypatch)


def test_classify_judges_a_dead_login_by_the_passed_now_not_the_wall_clock():
    verdict, wording = classify(_row(left=timedelta(hours=60)), NOW)
    assert verdict is Verdict.WINDOW and wording is not None
    assert classify(_row(left=timedelta(hours=-1)), NOW)[0] is Verdict.CLEAR


def test_a_failed_clear_is_retried_on_the_next_poll(world, flaky):
    watch = _watch()
    watch.observe([_row()])
    flaky.down = True
    watch.observe([_row(left=timedelta(days=30))])
    assert key_for("soon", "joe") in _open(world)
    flaky.down = False
    watch.observe([_row(left=timedelta(days=30))])
    assert _open(world) == {}


def test_a_failed_close_of_the_replaced_stage_is_retried(world, flaky):
    watch = _watch()
    watch.observe([_row(left=timedelta(hours=60))])
    flaky.down = True
    watch.observe([_row(left=timedelta(hours=20))])
    flaky.down = False
    watch.observe([_row(left=timedelta(hours=20))])
    assert list(_open(world)) == [key_for("urgent", "joe")]


def test_a_failed_boot_sweep_is_retried(world, flaky):
    _watch().observe([_row()])
    fresh = _watch()
    flaky.down = True
    fresh.observe([_row(left=timedelta(days=30))])
    flaky.down = False
    fresh.observe([_row(left=timedelta(days=30))])
    assert _open(world) == {}


def test_a_failed_resolve_of_a_removed_account_is_retried(world, flaky):
    watch = _watch()
    watch.observe([_row()])
    flaky.down = True
    watch.observe([])
    flaky.down = False
    watch.observe([])
    assert _open(world) == {}


def test_restart_unknown_then_urgent_closes_the_old_soon_alert(world):
    _watch().observe([_row(left=timedelta(hours=60))])
    fresh = _watch()
    fresh.observe([_row(state="unknown")])
    fresh.observe([_row(left=timedelta(hours=20))])
    assert list(_open(world)) == [key_for("urgent", "joe")]


def test_a_row_that_fails_to_classify_keeps_its_alert(world):
    watch = _watch()
    watch.observe([_row()])
    before = _open(world)[key_for("soon", "joe")]["id"]
    watch.observe([SimpleNamespace(id="joe")])
    watch.observe([_row()])
    assert _open(world)[key_for("soon", "joe")]["id"] == before


def test_a_renamed_account_re_raises_with_the_new_name(world):
    watch = _watch()
    watch.observe([_row(name="old name")])
    watch.observe([_row(name="new name")])
    assert _open(world)[key_for("soon", "joe")]["params"]["name"] == "new name"


class _Queue:

    def __init__(self) -> None:
        self.jobs: List[Callable[[], None]] = []

    def submit(self, fn: Callable[[], None]) -> "Future[None]":
        self.jobs.append(fn)
        return Future()

    def run_next(self) -> None:
        self.jobs.pop(0)()

    def drain(self) -> None:
        while self.jobs:
            self.run_next()


def _queued() -> "tuple[LoginExpiryAlerts, _Queue]":
    queue = _Queue()
    return LoginExpiryAlerts(executor=queue, clock=lambda: NOW), queue


def test_a_removal_retry_survives_a_poll_that_lands_while_the_job_fails(world, flaky):
    watch, queue = _queued()
    watch.observe([_row()])
    queue.drain()
    watch.observe([])
    flaky.down = True
    flaky.on_fail = lambda: watch.observe([])
    queue.run_next()
    flaky.down = False
    queue.drain()
    watch.observe([])
    queue.drain()
    assert _open(world) == {}


def test_a_removal_retry_never_closes_the_alert_of_an_account_that_came_back(world, flaky):
    watch, queue = _queued()
    watch.observe([_row()])
    queue.drain()
    watch.observe([])
    flaky.down = True
    flaky.on_fail = lambda: watch.observe([_row()])
    queue.run_next()
    flaky.down = False
    queue.drain()
    watch.observe([_row()])
    queue.drain()
    assert key_for("soon", "joe") in _open(world)


def test_an_old_failing_clear_does_not_undo_a_newer_clear(world, flaky):
    watch, queue = _queued()
    watch.observe([])
    queue.drain()
    watch.observe([_row(left=timedelta(days=30))])
    flaky.down = True

    def newer_polls() -> None:
        watch.observe([_row()])
        watch.observe([_row(left=timedelta(days=30))])

    flaky.on_fail = newer_polls
    queue.run_next()
    flaky.down = False
    queue.drain()
    watch.observe([_row(left=timedelta(days=30))])
    assert queue.jobs == []


def test_an_old_failing_apply_does_not_undo_a_newer_wording(world, flaky):
    watch, queue = _queued()
    watch.observe([])
    queue.drain()
    watch.observe([_row()])
    flaky.down = True

    def newer_polls() -> None:
        watch._clock = lambda: NOW + timedelta(hours=14)
        watch.observe([_row()])
        watch._clock = lambda: NOW
        watch.observe([_row()])

    flaky.on_fail = newer_polls
    queue.run_next()
    flaky.down = False
    queue.drain()
    watch.observe([_row()])
    assert queue.jobs == []


def test_a_failed_sweep_is_retried_even_when_a_poll_lands_mid_failure(world, flaky):
    _watch().observe([_row()])
    watch, queue = _queued()
    watch.observe([_row(left=timedelta(days=30))])
    flaky.down = True
    flaky.on_fail = lambda: watch.observe([_row(left=timedelta(days=30))])
    queue.run_next()
    flaky.down = False
    watch.observe([_row(left=timedelta(days=30))])
    queue.drain()
    assert _open(world) == {}
