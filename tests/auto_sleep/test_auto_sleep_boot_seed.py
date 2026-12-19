
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src.core.attention import wiring_builders
from src.core.attention.evidence import EvidenceIdentity
from src.core.auto_sleep.idle_seed import SOURCE_OWNER_READ
from src.core.auto_sleep.read_times import prune_to_live
from src.core.auto_sleep.sleeper import AutoSleeper, BOOT_GRACE_SECONDS
from src.core.unread_store import UnreadStore
from tests.test_auto_sleep_sleeper import NOW, _add, _run, world  # noqa: F401

TMUX, EPOCH = "carnivore_s1", 1790090836


def _thunk(monkeypatch, store, turn_end_min):
    found = [] if turn_end_min is None else [(NOW - timedelta(minutes=turn_end_min), "t")]
    monkeypatch.setattr(wiring_builders, "resolve_claude_seed", lambda **_: (found, None))
    evidence = SimpleNamespace(identity=EvidenceIdentity("cloude", TMUX, EPOCH, None, None), agent_family="claude",
                               registry=None, transcript=None)
    manager = SimpleNamespace(_unread_store=store, _registry=SimpleNamespace(sessions={}))
    obs = SimpleNamespace(evidence=evidence, observed_at=NOW)
    return wiring_builders.idle_seed_thunk(manager, SimpleNamespace(session_id="s"), obs)


def _store_read(tmp_path, minutes_ago):
    store = UnreadStore(tmp_path / "unread.json")
    if minutes_ago is not None:
        store.read_times._clock = lambda: NOW - timedelta(minutes=minutes_ago)
        store.set_flag(TMUX, "auto", True, epoch=EPOCH)
        store.clear(TMUX, EPOCH)
    return store


def _seed_run(w, sid, thunk):
    w.clock.forget(sid)
    w.clock._seeded.discard(sid)
    w.clock.observe(sid, f"{TMUX}@1", "idle", None, NOW, seed=thunk)


def test_clear_records_the_read_time_and_it_survives_a_reload(tmp_path):
    path = tmp_path / "unread.json"
    store = UnreadStore(path)
    store.set_flag(TMUX, "auto", True, epoch=EPOCH)
    assert store.read_times.get(UnreadStore.compose_key(TMUX, EPOCH)) is None
    store.clear(TMUX, EPOCH)
    again = UnreadStore(path)
    assert again.read_times.get(UnreadStore.compose_key(TMUX, EPOCH)) is not None


def test_clear_auto_records_the_read_time(tmp_path):
    store = UnreadStore(tmp_path / "unread.json")
    store.set_flag(TMUX, "auto", True, epoch=EPOCH)
    assert store.clear_auto(TMUX, EPOCH)
    assert store.read_times.get(UnreadStore.compose_key(TMUX, EPOCH)) is not None


def test_the_seed_thunk_takes_the_later_of_turn_end_and_read(tmp_path, monkeypatch):
    result = _thunk(monkeypatch, _store_read(tmp_path, 20), 180)()
    assert result.source == SOURCE_OWNER_READ and result.since == NOW - timedelta(minutes=20)


def test_a_never_read_instance_keeps_the_turn_end(tmp_path, monkeypatch):
    assert _thunk(monkeypatch, _store_read(tmp_path, None), 180)().since == NOW - timedelta(minutes=180)


def test_the_read_time_never_stands_in_for_a_missing_turn_end(tmp_path, monkeypatch):
    result = _thunk(monkeypatch, _store_read(tmp_path, 180), None)()
    assert result.since == NOW and result.source != SOURCE_OWNER_READ


def test_a_read_older_than_the_turn_end_changes_nothing(tmp_path, monkeypatch):
    assert _thunk(monkeypatch, _store_read(tmp_path, 300), 60)().since == NOW - timedelta(minutes=60)


def test_read_20_minutes_before_a_restart_is_not_slept_until_60_minutes_after_the_read(world, tmp_path, monkeypatch):
    sid, uuid = _add(world)
    _seed_run(world, sid, _thunk(monkeypatch, _store_read(tmp_path, 20), 180))
    assert _run(world) == []
    world.sleeper._now = lambda: NOW + timedelta(minutes=41)
    assert _run(world) == [uuid]


def test_a_never_read_session_keeps_the_turn_end_seed(world, tmp_path, monkeypatch):
    sid, uuid = _add(world)
    _seed_run(world, sid, _thunk(monkeypatch, _store_read(tmp_path, None), 180))
    assert _run(world) == [uuid]


def _graced(w):
    return AutoSleeper(w.app_state, w.clock, sleep=w.sleeper._sleep, config_path=w.sleeper._config_path,
                       db_path=w.sleeper._db_path, now=lambda: w.now, listeners=w.sleeper._take_listeners)


def test_no_timer_sleep_inside_the_boot_grace_and_sleep_after_it(world):
    sid, uuid = _add(world, idle_minutes=24 * 60)
    world.now = NOW
    sleeper = _graced(world)
    assert _run_pass(sleeper) == []
    assert world.calls == []
    verdict = sleeper.verdict_for(sid)
    assert verdict.code == "idle_waiting" and verdict.detail == "boot_grace"
    assert verdict.idle_since is not None and verdict.threshold_minutes == 60
    world.now = NOW + timedelta(seconds=BOOT_GRACE_SECONDS + 1)
    assert _run_pass(sleeper) == [uuid]


def _run_pass(sleeper):
    return asyncio.run(sleeper.pass_once())


def _read_log(tmp_path):
    store = _store_read(tmp_path, 10)
    return store, UnreadStore.compose_key(TMUX, EPOCH)


def test_read_times_are_pruned_to_live_instances(tmp_path):
    store, key = _read_log(tmp_path)
    prune_to_live(store.read_times, [(TMUX, EPOCH)])
    assert store.read_times.get(key) is not None
    prune_to_live(store.read_times, [(TMUX, EPOCH + 5)])
    assert store.read_times.get(key) is None
    assert UnreadStore(tmp_path / "unread.json").read_times.get(key) is None


def test_an_empty_live_set_prunes_nothing(tmp_path):
    store, key = _read_log(tmp_path)
    prune_to_live(store.read_times, [])
    prune_to_live(store.read_times, [(None, None)])
    assert store.read_times.get(key) is not None


def _pass_with(world, tmp_path, *, finished, epochs):
    store, key = _read_log(tmp_path)
    mgr = world.manager
    mgr._unread_store, mgr._unread_epochs = store, epochs
    mgr.boot_readopt_finished = finished
    mgr._registry.sessions["ses_1"] = SimpleNamespace(tmux_session="carnivore_other", tmux_created_epoch=999)
    _run(world)
    return store.read_times.get(key)


def test_a_pass_during_an_unfinished_boot_readopt_prunes_nothing(world, tmp_path):
    assert _pass_with(world, tmp_path, finished=False, epochs={"carnivore_other": 7}) is not None


def test_a_pass_after_the_boot_readopt_prunes(world, tmp_path):
    assert _pass_with(world, tmp_path, finished=True, epochs={"carnivore_other": 7}) is None


def test_a_live_session_is_judged_on_tmuxs_epoch_not_the_rows(world, tmp_path):
    store, key = _read_log(tmp_path)
    mgr = world.manager
    mgr._unread_store, mgr._unread_epochs, mgr.boot_readopt_finished = store, {TMUX: EPOCH}, True
    mgr._registry.sessions["ses_1"] = SimpleNamespace(tmux_session=TMUX, tmux_created_epoch=EPOCH + 100)
    _run(world)
    assert store.read_times.get(key) is not None
