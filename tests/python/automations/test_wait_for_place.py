
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

import src.config  # noqa: F401
from src.core.automations import models as m
from src.core.automations import notify_policy, targets, waiting
from src.core.automations.scheduler import Scheduler
from src.core.automations.store import AutomationStore
from src.core.automations.store_schema import storage_for

BASE = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc).timestamp()
CARD = {"kind": "swarm_card", "project_id": 1, "title": "t", "summary": "s"}
NEVER = "0 3 1 1 *"


class Clock:

    def __init__(self, now: float) -> None:
        self.now = now
        self.pass_over: Optional[asyncio.Event] = None

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(tmp_path, monkeypatch):
    ran: List[str] = []
    alerts: List[Dict[str, Any]] = []

    async def runner(ctx, automation, run):
        ran.append(automation["name"])
        if clock.pass_over is not None:
            await clock.pass_over.wait()
        return m.RunOutcome(status=m.SUCCEEDED, report={"ok": True})

    for kind in m.TARGET_KINDS:
        monkeypatch.setitem(targets.RUNNERS, kind, runner)
    monkeypatch.setattr(notify_policy.alert_service, "raise_alert",
                        lambda key, **kw: alerts.append({"key": key, **kw}) or {"id": len(alerts)})
    clock = Clock(BASE)
    store = AutomationStore(storage_for(tmp_path), clock=clock)
    return SimpleNamespace(store=store, clock=clock, ran=ran, alerts=alerts, boot="boot-1")


def _hold_places(env, count: int = 2, prefix: str = "busy") -> List[str]:
    ids = []
    for i in range(count):
        auto = env.store.create(name=f"{prefix}{i}", cron=NEVER, target=CARD)
        run = env.store.insert_run(auto["automation_id"], env.boot)
        env.store.update_run(run["run_id"], status="running")
        ids.append(run["run_id"])
    assert len(env.store.live_runs()) >= count
    return ids


def _pass(env, at: float, boot: str = "") -> None:
    scheduler = Scheduler(SimpleNamespace(), env.store, clock=env.clock, boot_id=boot or env.boot)

    async def go() -> None:
        env.clock.now = at
        env.clock.pass_over = asyncio.Event()
        await scheduler.pass_once()
        env.clock.pass_over.set()
        if scheduler._tasks:
            await asyncio.gather(*list(scheduler._tasks))

    asyncio.run(go())


def _due(env, name: str, cron: str = "*/15 * * * *", **extra: Any) -> Dict[str, Any]:
    return env.store.create(name=name, cron=cron, target=CARD, **extra)


def _end(env, run_id: str) -> None:
    env.store.update_run(run_id, status="succeeded", ended_at=env.clock.now)


def _statuses(env, name: str) -> List[tuple]:
    aid = next(a["automation_id"] for a in env.store.list_all() if a["name"] == name)
    return [(r["status"], r["reason"], r["skip_count"]) for r in reversed(env.store.runs(aid, limit=50))]


def test_third_due_slot_runs_when_a_place_frees(env):
    holders = _hold_places(env)
    auto = _due(env, "daily")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    assert _statuses(env, "daily") == [("claimed", "two_runs_running", 0)] and env.ran == []
    assert env.alerts == []
    _end(env, holders[0])
    _pass(env, slot + 60)
    assert env.ran == ["daily"] and _statuses(env, "daily") == [("succeeded", None, 0)]
    assert env.alerts == []


def test_first_come_first_served(env):
    holders = _hold_places(env)
    first, second = _due(env, "first"), _due(env, "second")
    slot = max(first["next_fire_at"], second["next_fire_at"])
    _pass(env, slot + 1)
    assert env.ran == [] and len(env.store.waiting_runs()) == 2
    _end(env, holders[0])
    _pass(env, slot + 30)
    assert env.ran == ["first"]
    assert [r["automation_id"] for r in env.store.waiting_runs()] == [second["automation_id"]]
    _end(env, holders[1])
    _pass(env, slot + 60)
    assert env.ran == ["first", "second"]


def test_three_due_at_once_run_two_and_wait_one(env, monkeypatch):
    started: List[str] = []

    async def hold(ctx, automation, run):
        started.append(automation["name"])
        await asyncio.Event().wait()

    for kind in m.TARGET_KINDS:
        monkeypatch.setitem(targets.RUNNERS, kind, hold)
    autos = [_due(env, n) for n in ("a", "b", "c")]
    scheduler = Scheduler(SimpleNamespace(), env.store, clock=env.clock, boot_id=env.boot)

    async def go() -> None:
        env.clock.now = max(a["next_fire_at"] for a in autos) + 1
        await scheduler.pass_once()
        await asyncio.sleep(0)
        for task in list(scheduler._tasks):
            task.cancel()
        await asyncio.gather(*scheduler._tasks, return_exceptions=True)

    asyncio.run(go())
    assert started == ["a", "b"] and [r["automation_id"] for r in env.store.waiting_runs()] == [autos[2]["automation_id"]]
    assert not [a for a in env.alerts if a["title_key"].endswith("not_run.title")]


def test_limit_reached_gives_one_skip_row_and_one_alert(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    _pass(env, slot + waiting.WAIT_LIMIT_S - 5)
    assert env.alerts == [] and len(env.store.waiting_runs()) == 1
    _pass(env, slot + waiting.WAIT_LIMIT_S + 5)
    assert _statuses(env, "daily") == [("skipped", "two_runs_running", 1)] and env.ran == []
    assert len(env.alerts) == 1
    alert = env.alerts[0]
    assert alert["params"]["automation"] == "daily" and "busy0" in alert["params"]["running"] and alert["params"]["due"]
    assert alert["key"].startswith("automation.failed.")
    _pass(env, slot + waiting.WAIT_LIMIT_S + 60)
    assert len(env.alerts) == 1


def test_coalescing_never_swallows_a_later_days_alert(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *")
    slot = auto["next_fire_at"]
    for day in (0, 1):
        _pass(env, slot + day * 86400 + 1)
        _pass(env, slot + day * 86400 + waiting.WAIT_LIMIT_S + 5)
    assert _statuses(env, "daily") == [("skipped", "two_runs_running", 2)]
    assert len(env.alerts) == 2 and env.alerts[0]["key"] != env.alerts[1]["key"]


def test_restart_during_a_wait_keeps_the_slot_and_starts_no_storm(env):
    holders = _hold_places(env)
    auto = _due(env, "daily")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    env.store.reconcile_boot("boot-2")
    assert [(r["status"], r["boot_id"]) for r in env.store.waiting_runs()] == [("claimed", "boot-2")]
    assert {env.store.run(h)["reason"] for h in holders} == {"interrupted"}
    _pass(env, slot + 30, boot="boot-2")
    assert env.ran == ["daily"]
    _pass(env, slot + 40, boot="boot-2")
    assert env.ran == ["daily"] and env.alerts == []


def test_stale_waiting_slot_with_a_free_place_follows_the_misfire_choice_run_once(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *", misfire="run_once")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    env.store.reconcile_boot("boot-2")
    _pass(env, slot + 3 * 3600, boot="boot-2")
    assert env.ran == ["daily"] and env.alerts == []


def test_stale_waiting_slot_with_a_free_place_follows_the_misfire_choice_skip(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *", misfire="skip")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    env.store.reconcile_boot("boot-2")
    _pass(env, slot + 3 * 3600, boot="boot-2")
    assert env.ran == [] and _statuses(env, "daily") == [("skipped", "missed_slot", 1)] and env.alerts == []


def test_stale_waiting_slot_with_both_places_still_taken_alerts_once(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    env.store.reconcile_boot(env.boot)
    _pass(env, slot + waiting.WAIT_LIMIT_S + 3 * 3600)
    assert _statuses(env, "daily") == [("skipped", "two_runs_running", 1)] and len(env.alerts) == 1


def test_a_job_never_queues_behind_itself(env):
    _hold_places(env)
    auto = _due(env, "often", cron="*/15 * * * *")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    assert waiting.deadline(env.store.waiting_runs()[0], env.store.get(auto["automation_id"])) == slot + 900.0
    _pass(env, slot + 900 + 1)
    rows = _statuses(env, "often")
    assert rows == [("skipped", "two_runs_running", 1), ("claimed", "two_runs_running", 0)]
    assert len(env.alerts) == 1 and len(env.store.waiting_runs()) == 1


def test_notify_off_ends_the_slot_without_an_alert(env):
    _hold_places(env)
    auto = _due(env, "quiet", cron="0 17 * * *", delivery={"notify": False})
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    _pass(env, slot + waiting.WAIT_LIMIT_S + 5)
    assert _statuses(env, "quiet") == [("skipped", "two_runs_running", 1)] and env.alerts == []


def test_run_now_when_full_still_skips_and_never_waits(env):
    _hold_places(env)
    auto = _due(env, "manual", cron=NEVER)
    scheduler = Scheduler(SimpleNamespace(), env.store, clock=env.clock, boot_id=env.boot)
    row = asyncio.run(scheduler.run_now(auto["automation_id"]))
    assert (row["status"], row["reason"], row["trigger"]) == ("skipped", "two_runs_running", "run_now")
    assert env.store.waiting_runs() == [] and env.alerts == []


def test_a_waiting_slot_wakes_the_loop_at_its_deadline(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    scheduler = Scheduler(SimpleNamespace(), env.store, clock=env.clock, boot_id=env.boot)
    assert 0 < scheduler._timeout() <= waiting.WAIT_LIMIT_S


def test_wait_limit_is_one_hour_and_capped_by_the_next_slot(env):
    assert waiting.WAIT_LIMIT_S == 3600.0
    _hold_places(env)
    often = _due(env, "often", cron="*/15 * * * *")
    hourly = _due(env, "daily", cron="0 17 * * *")
    assert often["next_fire_at"] < hourly["next_fire_at"]
    _pass(env, often["next_fire_at"] + 1)
    first = env.store.waiting_runs()[0]
    assert waiting.deadline(first, often) == first["slot_at"] + 900.0
    _pass(env, hourly["next_fire_at"] + 1)
    second = next(r for r in env.store.waiting_runs() if r["automation_id"] == hourly["automation_id"])
    assert waiting.deadline(second, hourly) == second["slot_at"] + 3600.0


def test_a_frequent_job_alerts_once_a_day_even_when_it_runs_in_between(env):
    holders = _hold_places(env)
    auto = _due(env, "often", cron="*/15 * * * *")
    slot = auto["next_fire_at"]
    for k in range(4):
        _pass(env, slot + k * 900 + 1)
    _pass(env, slot + 4 * 900 + 1)
    assert len(env.alerts) == 1 and _statuses(env, "often")[0] == ("skipped", "two_runs_running", 4)
    _end(env, holders[0])
    _pass(env, slot + 4 * 900 + 30)
    assert env.ran == ["often"]
    more = _hold_places(env, 1, prefix="later")
    assert more and len(env.store.live_runs()) >= 2
    for k in range(5, 8):
        _pass(env, slot + k * 900 + 1)
    assert _statuses(env, "often")[2] == ("skipped", "two_runs_running", 2)
    assert len(env.alerts) == 1


def test_a_long_block_alerts_once_a_day_and_says_how_many_runs_were_missed(env):
    _hold_places(env)
    auto = _due(env, "often", cron="*/15 * * * *")
    slot = auto["next_fire_at"]
    for k in range(95):
        _pass(env, slot + k * 900 + 1)
    assert [a["title_key"] for a in env.alerts] == ["app_alert.automation.not_run.title", "app_alert.automation.not_run.repeated.title"]
    assert env.alerts[1]["params"]["count"] == "93"
    assert env.alerts[1]["params"]["running"] == env.alerts[0]["params"]["running"] != ""
    assert notify_policy._not_run_title(2, False) == "app_alert.automation.not_run.repeated.unnamed.title"


def test_a_daily_job_that_misses_several_days_alerts_each_day(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *")
    slot = auto["next_fire_at"]
    for day in range(3):
        _pass(env, slot + day * 86400 + 1)
        _pass(env, slot + day * 86400 + waiting.WAIT_LIMIT_S + 5)
    assert len(env.alerts) == 3


def test_a_late_catch_up_that_barely_waited_raises_no_alert(env):
    _hold_places(env)
    auto = _due(env, "often", cron="*/15 * * * *", misfire="run_once")
    slot = auto["next_fire_at"]
    _pass(env, slot + 890)
    assert [r["trigger"] for r in env.store.waiting_runs()] == ["catch_up"]
    _pass(env, slot + 905)
    assert env.alerts == []
    assert [r["trigger"] for r in env.store.waiting_runs()] == ["schedule"]


def test_alert_names_no_english_weekday_and_an_unnamed_title_when_nothing_is_known(env):
    _hold_places(env)
    auto = _due(env, "daily", cron="0 17 * * *")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    holders = [r for r in env.store.live_runs() if r["status"] == "running"]
    for r in holders:
        env.store.update_run(r["run_id"], status="running")
    _pass(env, slot + waiting.WAIT_LIMIT_S + 5)
    due = env.alerts[0]["params"]["due"]
    assert due[:4].isdigit() and ":" in due and not any(day in due for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"))
    assert "other automations" not in str(env.alerts[0]["params"])
    assert notify_policy.tell_not_run({"name": "x", "delivery": {}}, "run_1", 0.0, [], None)
    assert env.alerts[-1]["title_key"] == "app_alert.automation.not_run.unnamed.title" and env.alerts[-1]["params"]["running"] == ""


def test_a_vanished_run_never_kills_the_pass_and_others_still_run(env):
    a, b = _due(env, "a"), _due(env, "b")
    now = max(a["next_fire_at"], b["next_fire_at"]) + 1
    claimed = env.store.claim_due(now, env.boot)
    assert len(claimed) == 2
    env.store.delete(a["automation_id"])
    stale = list(claimed)
    real = env.store.pending_runs
    env.store.pending_runs = lambda: stale
    try:
        _pass(env, now)
    finally:
        env.store.pending_runs = real
    assert env.ran == ["b"] and [r for r in env.store.live_runs() if r["status"] == "claimed"] == []


def test_a_claim_left_behind_without_a_reason_is_picked_up_again(env):
    auto = _due(env, "left")
    slot = auto["next_fire_at"]
    assert len(env.store.claim_due(slot + 1, env.boot)) == 1
    _pass(env, slot + 5)
    assert env.ran == ["left"] and _statuses(env, "left") == [("succeeded", None, 0)]


def test_cancel_during_the_gates_is_not_overwritten_by_a_start(env, monkeypatch):
    from src.core.automations import gates
    auto = _due(env, "racy")
    slot = auto["next_fire_at"]
    real = gates.evaluate

    def cancelling(automation, run, live, hint=None):
        verdict = real(automation, run, live, hint)
        env.store.update_run(run["run_id"], status="cancelled", ended_at=env.clock.now)
        return verdict

    monkeypatch.setattr(gates, "evaluate", cancelling)
    _pass(env, slot + 1)
    assert env.ran == [] and _statuses(env, "racy") == [("cancelled", None, 0)]


def test_cancel_run_on_a_waiting_slot_ends_it_and_it_never_runs(env):
    holders = _hold_places(env)
    auto = _due(env, "daily")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    waiter = env.store.waiting_runs()[0]
    scheduler = Scheduler(SimpleNamespace(), env.store, clock=env.clock, boot_id=env.boot)
    assert asyncio.run(scheduler.cancel_run(waiter["run_id"]))["status"] == "cancelled"
    _end(env, holders[0])
    _pass(env, slot + 60)
    assert env.ran == [] and _statuses(env, "daily") == [("cancelled", "two_runs_running", 0)]


def test_delete_during_a_wait_leaves_nothing_and_the_pass_runs(env):
    _hold_places(env)
    auto = _due(env, "daily")
    _pass(env, auto["next_fire_at"] + 1)
    assert len(env.store.waiting_runs()) == 1
    env.store.delete(auto["automation_id"])
    _pass(env, auto["next_fire_at"] + 60)
    assert env.store.waiting_runs() == [] and env.alerts == []


def test_pause_and_disable_during_a_wait_end_it_with_their_own_reason_and_no_alert(env, monkeypatch):
    from src.core.automations import pause
    _hold_places(env)
    paused, off = _due(env, "paused"), _due(env, "off")
    slot = max(paused["next_fire_at"], off["next_fire_at"])
    _pass(env, slot + 1)
    assert len(env.store.waiting_runs()) == 2
    env.store.set_enabled(off["automation_id"], False)
    monkeypatch.setattr(pause, "is_paused", lambda path=None: True)
    _pass(env, slot + 30)
    assert _statuses(env, "paused")[0][:2] == ("skipped", "scheduler_paused")
    assert _statuses(env, "off")[0][:2] == ("skipped", "scheduler_paused") or _statuses(env, "off")[0][:2] == ("skipped", "disabled")
    assert env.alerts == [] and env.store.waiting_runs() == []


def test_edit_during_a_wait_uses_the_new_name_in_the_alert(env):
    _hold_places(env)
    auto = _due(env, "old name", cron="0 17 * * *")
    slot = auto["next_fire_at"]
    _pass(env, slot + 1)
    env.store.update(auto["automation_id"], env.store.get(auto["automation_id"])["revision"], name="new name")
    _pass(env, slot + waiting.WAIT_LIMIT_S + 5)
    assert env.alerts[0]["params"]["automation"] == "new name"


def test_running_counter_does_not_count_a_waiting_slot(env):
    from contextlib import closing as _closing
    from src.core.automations import run_feed
    _hold_places(env)
    auto = _due(env, "daily")
    _pass(env, auto["next_fire_at"] + 1)
    sql, args = run_feed.counter_clause("running", env.clock.now)
    with _closing(env.store._read()) as conn:
        count = conn.execute(f"SELECT COUNT(*) FROM runs r WHERE {sql}", args).fetchone()[0]
    assert len(env.store.waiting_runs()) == 1 and count == 2


def test_the_waiting_event_is_written_by_the_real_pass(env, monkeypatch):
    from src.core.automations import scheduler_log
    lines: List[tuple] = []
    monkeypatch.setattr(scheduler_log, "write", lambda event, **fields: lines.append((event, fields)))
    _hold_places(env)
    auto = _due(env, "daily")
    _pass(env, auto["next_fire_at"] + 1)
    assert [f["automation_id"] for e, f in lines if e == "waiting"] == [auto["automation_id"]]


def test_the_real_loop_wakes_a_waiting_slot_when_a_run_ends(env):
    holders = _hold_places(env)
    auto = _due(env, "daily")
    slot = auto["next_fire_at"]
    env.clock.now = slot + 1

    async def go() -> List[str]:
        scheduler = Scheduler(SimpleNamespace(), env.store, clock=env.clock, boot_id=env.boot)
        scheduler._loop = asyncio.get_running_loop()
        loop_task = asyncio.create_task(scheduler._pass_loop())
        for _ in range(100):
            await asyncio.sleep(0.02)
            if env.store.waiting_runs():
                break
        assert len(env.store.waiting_runs()) == 1 and env.ran == []
        await asyncio.to_thread(_end, env, holders[0])
        for _ in range(150):
            await asyncio.sleep(0.02)
            if env.ran:
                break
        loop_task.cancel()
        await asyncio.gather(loop_task, *scheduler._tasks, return_exceptions=True)
        return list(env.ran)

    assert asyncio.run(go()) == ["daily"]
