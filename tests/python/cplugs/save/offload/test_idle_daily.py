
from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, List

import pytest
from fastapi import HTTPException

from src.plugins.save.offload import batch_routes, daily, list_routes, routes
from src.plugins.save.offload import constants as C
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.save.offload.fleet import conv_id, store_settings
from tests.python.cplugs.save.offload.test_agent_daily import DAY, asleep_fleet, offloaded


def idle_fleet(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, *, idle_days: float = 31.0, sessions: int = 3, **switches: Any) -> Any:
    return asleep_fleet(tmp_path, monkeypatch, agent=[], idle_days=idle_days, sessions=sessions, **({"offloadIdleDaily": True, "offloadAgentDaily": False} | switches))


def run_idle() -> Any:
    out = batch_routes.start_idle_daily()
    assert batch_routes.RUNNER.join(timeout=60)
    return out


def test_the_idle_switch_off_does_nothing(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch, offloadIdleDaily=False)
    with pytest.raises(HTTPException) as caught:
        batch_routes.start_idle_daily()
    assert caught.value.status_code == 409 and caught.value.detail["code"] == C.CODE_IDLE_DAILY_DISABLED
    assert daily.tick(world.vault.root, world.state, time.time()) is False
    assert offloaded(world) == frozenset() and batch_routes.RUNNER.latest() is None


def test_the_offload_switch_off_does_nothing_even_with_the_idle_switch_on(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch, offloadEnabled=False)
    with pytest.raises(HTTPException) as caught:
        batch_routes.start_idle_daily()
    assert caught.value.detail["code"] == C.CODE_OFFLOAD_DISABLED
    assert daily.tick(world.vault.root, world.state, time.time()) is False and offloaded(world) == frozenset()


def test_an_eligible_session_idle_thirty_one_days_is_offloaded_at_the_batch_idle_default(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch)
    out = run_idle()
    assert out is not None and out.idle_days == C.DEFAULT_IDLE_DAYS == 30
    assert offloaded(world) == {conv_id(1), conv_id(2), conv_id(3)} and not world.transcript(conv_id(1)).exists()


def test_a_session_idle_twenty_nine_days_is_skipped(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch, idle_days=29.0)
    assert batch_routes.start_idle_daily() is None
    assert batch_routes.RUNNER.latest() is None and offloaded(world) == frozenset() and world.transcript(conv_id(1)).exists()


def test_an_open_session_is_skipped(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch, sessions=2)
    monkeypatch.setattr(sdk, "read_running", lambda: RunningScan(frozenset({conv_id(1)}), 0))
    run_idle()
    assert offloaded(world) == {conv_id(2)} and world.transcript(conv_id(1)).exists()


def test_a_current_session_is_skipped(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch, sessions=2)
    idle = time.time() - 31 * DAY
    rows = (SessionFacts("S1", None, 1, "local", "running", None, False, False, conv_id(1), idle), SessionFacts("S2", None, 1, "local", "stopped", "slept_by_user", False, True, conv_id(2), idle))
    monkeypatch.setattr(sdk, "read_snapshot", lambda: ChainSnapshot(rows, {}))
    run_idle()
    assert offloaded(world) == {conv_id(2)} and world.transcript(conv_id(1)).exists()


def test_a_wake_scheduled_session_is_skipped(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch, sessions=2)
    monkeypatch.setattr(routes.session_wakes, "scheduled", lambda asleep: frozenset({"S1"}))
    run_idle()
    assert offloaded(world) == {conv_id(2)} and world.transcript(conv_id(1)).exists()


def test_the_vault_behind_a_session_keeps_it(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch, sessions=2)
    with world.transcript(conv_id(1)).open("a", encoding="utf-8") as handle:
        handle.write("{}\n")
    run_idle()
    assert offloaded(world) == {conv_id(2)}


def test_turning_the_idle_switch_off_mid_run_stops_the_run(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch)
    real = batch_routes.offload_one

    def flipping(session_uuid: str, agent_bar: bool = False, idle_daily: bool = False, pinned: Any = None) -> Any:
        result = real(session_uuid, agent_bar, idle_daily, pinned)
        world.live["offloadIdleDaily"] = False
        return result

    monkeypatch.setattr(batch_routes, "offload_one", flipping)
    out = run_idle()
    assert offloaded(world) == {conv_id(1)}
    final = batch_routes.RUNNER.get(out.id)
    assert final.state == C.BATCH_STOPPED and final.count(C.ITEM_FAILED) == 0
    assert [(i.status, i.code) for i in final.items][-1] == (C.ITEM_SKIPPED, C.CODE_IDLE_DAILY_DISABLED)
    assert batch_routes.offload_one("S2").code != C.CODE_IDLE_DAILY_DISABLED


def test_the_daily_cap_holds(tmp_path, monkeypatch) -> None:
    world = idle_fleet(tmp_path, monkeypatch)
    monkeypatch.setattr(C, "IDLE_DAILY_MAX_SESSIONS", 2)
    out = run_idle()
    assert out.max_sessions == 2 and out.planned == 2 and len(offloaded(world)) == 2


def test_the_cap_is_a_sane_named_number() -> None:
    assert 0 < C.IDLE_DAILY_MAX_SESSIONS <= C.BATCH_MAX_SESSIONS


def test_one_pass_runs_the_agent_sessions_first_then_the_idle_ones(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"], idle_days=6.0)
    idle = time.time()
    rows = (SessionFacts("S1", None, 1, "local", "stopped", "slept_by_user", False, True, conv_id(1), idle - 6 * DAY),
            SessionFacts("S2", "t2", 1, "local", "stopped", "slept_by_user", False, True, conv_id(2), idle - 31 * DAY),
            SessionFacts("S3", "t3", 1, "local", "stopped", "slept_by_user", False, True, conv_id(3), idle - 31 * DAY))
    monkeypatch.setattr(sdk, "read_snapshot", lambda: ChainSnapshot(rows, {}))
    world.live["offloadIdleDaily"] = True
    order: List[str] = []
    for name in ("start_agent_daily", "start_idle_daily"):
        monkeypatch.setattr(batch_routes, name, (lambda real, label: lambda: (order.append(label), real())[1])(getattr(batch_routes, name), name))
    assert daily.tick(world.vault.root, world.state, time.time()) is True
    daily._JOB.join(timeout=60)
    assert order == ["start_agent_daily", "start_idle_daily"]
    assert offloaded(world) == {conv_id(1), conv_id(2), conv_id(3)}


def test_the_idle_run_has_its_own_day_and_memory(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"], offloadIdleDaily=False)
    now = time.time()
    assert daily.tick(world.vault.root, world.state, now) is True
    daily._JOB.join(timeout=60)
    world.live["offloadIdleDaily"] = True
    assert daily.due(world.vault.root, now + 60, daily.IDLE) is True and daily.due(world.vault.root, now + 60, daily.AGENT) is False
    assert daily.tick(world.vault.root, world.state, now + 60) is True
    daily._JOB.join(timeout=60)
    assert daily.due(world.vault.root, now + 120, daily.IDLE) is False


def test_the_list_answer_carries_the_idle_switch(tmp_path, monkeypatch) -> None:
    idle_fleet(tmp_path, monkeypatch)
    assert list_routes.list_page(None, None, 10).idle_daily is True
    store_settings(monkeypatch, offloadEnabled=True)
    assert list_routes.list_page(None, None, 10).idle_daily is False


def test_a_deliberate_switch_off_is_never_a_failure_for_either_daily_kind() -> None:
    from src.plugins.save.offload import batch as batch_mod

    for code in (C.CODE_IDLE_DAILY_DISABLED, C.CODE_AGENT_DAILY_DISABLED):
        assert batch_mod.classify(batch_mod.StepResult(False, code)) == C.ITEM_SKIPPED
    assert batch_mod.classify(batch_mod.StepResult(False, C.CODE_MOVE_FAILED)) == C.ITEM_FAILED


def test_each_kind_is_stamped_when_it_actually_starts_not_when_the_pass_began(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"], offloadIdleDaily=True)
    start = time.time()
    clock = {"now": start}
    monkeypatch.setattr(daily, "time", SimpleNamespace(time=lambda: clock["now"]))
    real_join = batch_routes.RUNNER.join

    def long_join(timeout=None) -> bool:
        clock["now"] += 12 * 3600.0
        return real_join(60)

    monkeypatch.setattr(batch_routes.RUNNER, "join", long_join)
    daily._job(world.vault.root, start, (daily.AGENT, daily.IDLE))
    assert daily._read(world.vault.root, daily.IDLE)["last_attempt_at"] == pytest.approx(start + 12 * 3600.0, abs=60)
    assert daily.due(world.vault.root, start + 12 * 3600.0 + 23 * 3600.0, daily.IDLE) is False


def test_the_catalog_copy_takes_its_numbers_from_the_list_answer(tmp_path, monkeypatch) -> None:
    idle_fleet(tmp_path, monkeypatch)
    page = list_routes.list_page(None, None, 10)
    assert (page.idle_daily_days, page.idle_daily_max) == (C.DEFAULT_IDLE_DAYS, C.IDLE_DAILY_MAX_SESSIONS)
