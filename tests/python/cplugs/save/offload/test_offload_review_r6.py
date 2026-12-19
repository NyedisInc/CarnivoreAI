
from __future__ import annotations

import time
from typing import Any, Callable, List, Tuple

import pytest

from src.plugins.save.offload import batch_routes, constants as C, routes
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk import session_origins as origins
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.save.offload.fleet import store_settings
from tests.python.cplugs.save.offload.test_batch_by_name import offloaded
from tests.python.cplugs.save.offload.test_batch_by_name_pins import fresh_runner, live, stop_l  # noqa: F401
from tests.python.cplugs.save.offload.test_offload_review_r5 import age, items, stop_after_planning
from tests.python.cplugs.save.offload.test_retired_conversations import ID, live_row, running, world  # noqa: F401
from tests.python.cplugs.save.vault_helpers import World

DAY = 86400
PARENTS = {ID["c3"]: frozenset({ID["c2"]}), ID["c2"]: frozenset({ID["c1"]}), ID["d1"]: frozenset({ID["c2"]})}
IDLE = RunningScan(frozenset(), 0)


def fork(asleep: bool = False, idle_days: float = 40) -> SessionFacts:
    return SessionFacts("F", "fork", 1, "local", "stopped", "slept_by_user" if asleep else "closed_by_user", False, asleep, ID["d1"], time.time() - idle_days * DAY)


def closed_l(current: str = "c3", idle_days: float = 40) -> SessionFacts:
    return SessionFacts("L", "rotated", 1, "local", "stopped", "closed_by_user", False, False, ID[current], time.time() - idle_days * DAY)


def put(monkeypatch: pytest.MonkeyPatch, rows: List[SessionFacts], scan: RunningScan) -> Callable[[], None]:
    def apply() -> None:
        monkeypatch.setattr(sdk, "read_snapshot", lambda: ChainSnapshot(tuple(rows), PARENTS, {}))
        monkeypatch.setattr(sdk, "read_running", lambda: scan)
    apply()
    return apply


def arrange(world: World, monkeypatch: pytest.MonkeyPatch, c3_days: float = 40) -> None:
    for name, days in (("c1", 40), ("c2", 40), ("c3", c3_days), ("d1", 40)):
        age(world, name, days)
    store_settings(monkeypatch, offloadEnabled=True, offloadIdleDaily=True, offloadAgentDaily=True)
    monkeypatch.setattr(routes.session_wakes, "scheduled", lambda asleep: frozenset())


def outcome(world: World) -> Tuple[list, set]:
    return items(), {n for n in ID if ID[n] in offloaded(world)}


def test_the_idle_daily_does_not_take_a_closed_fork_that_shares_a_running_sessions_conversation(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch, c3_days=2)
    put(monkeypatch, [live_row(), fork()], running())
    out = batch_routes.start_idle_daily()
    assert out is None, "F shares c2 with the running L, so nothing is planned"
    assert batch_routes.RUNNER.latest() is None and not offloaded(live)


def test_a_holder_that_wakes_after_planning_stops_the_fork_at_its_turn(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch)
    put(monkeypatch, [closed_l(), fork()], IDLE)
    stop_after_planning(monkeypatch, lambda: put(monkeypatch, [live_row(), fork()], running()))
    batch_routes.start_idle_daily()
    done, held = outcome(live)
    assert "F" in [s for s, _, _ in done] and all(st == C.ITEM_SKIPPED for _, st, _ in done) and not held and live.transcript(ID["c3"]).exists()


def test_a_holder_whose_state_cannot_be_measured_refuses_the_session(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch)
    unknown = SessionFacts("L", "rotated", 1, "local", "unknown", None, False, False, ID["c3"], time.time() - 40 * DAY)
    put(monkeypatch, [unknown, fork()], IDLE)
    assert batch_routes.start_idle_daily() is None and not offloaded(live)


def test_the_agent_daily_does_not_take_a_sleeping_fork_that_shares_a_running_sessions_conversation(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch, c3_days=2)
    monkeypatch.setattr(origins, "unnamed_agent_made", lambda: frozenset({"F"}))
    put(monkeypatch, [live_row(), fork(asleep=True)], running())
    assert batch_routes.start_agent_daily() is None and not offloaded(live)


def test_the_approved_batch_still_takes_a_fork_next_to_a_running_session(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch, c3_days=2)
    put(monkeypatch, [live_row(), fork()], running())
    batch_routes.start_batch(None, 30, ["F"])
    assert items() == [("F", C.ITEM_OFFLOADED, "")] and {n for n in ID if ID[n] in offloaded(live)} == {"c1", "c2", "d1"}


def test_a_session_woken_used_and_closed_after_planning_is_skipped_by_the_idle_daily(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch)
    put(monkeypatch, [closed_l()], IDLE)
    stop_after_planning(monkeypatch, lambda: (age(live, "c3", 2), age(live, "c2", 2), put(monkeypatch, [closed_l(idle_days=0.0)], IDLE)))
    batch_routes.start_idle_daily()
    done, held = outcome(live)
    assert done == [("L", C.ITEM_SKIPPED, C.CODE_NOT_ELIGIBLE)] and not held


def test_the_agent_daily_rechecks_the_idle_age_at_the_turn_with_its_own_bar(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch)
    monkeypatch.setattr(origins, "unnamed_agent_made", lambda: frozenset({"F"}))
    put(monkeypatch, [fork(asleep=True)], IDLE)
    stop_after_planning(monkeypatch, lambda: put(monkeypatch, [fork(asleep=False, idle_days=0.04)], IDLE))
    batch_routes.start_agent_daily()
    done, held = outcome(live)
    assert [(s, st) for s, st, _ in done] == [("F", C.ITEM_SKIPPED)] and not held


def test_a_wake_rotate_close_after_planning_loses_nothing_new_to_the_daily_run(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch)
    put(monkeypatch, [closed_l("c2")], IDLE)
    stop_after_planning(monkeypatch, lambda: put(monkeypatch, [closed_l("c3")], IDLE))
    batch_routes.start_idle_daily()
    done, held = outcome(live)
    assert done == [("L", C.ITEM_SKIPPED, C.CODE_CHAIN_CHANGED)] and not held


def test_a_named_batch_without_pins_pins_server_side_at_its_start(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch, c3_days=2)
    stop_after_planning(monkeypatch, lambda: stop_l(monkeypatch))
    batch_routes.start_batch(None, 30, ["L"])
    done, held = outcome(live)
    assert done == [("L", C.ITEM_SKIPPED, C.CODE_CHAIN_CHANGED)] and not held and live.transcript(ID["c3"]).exists()


def test_a_named_batch_keeps_the_per_session_outcome_of_an_ineligible_name(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch, c3_days=2)
    put(monkeypatch, [live_row(), fork()], running())
    age(live, "d1", 0.1)
    batch_routes.start_batch(None, 30, ["F", "nobody", "L"])
    done, held = outcome(live)
    assert done == [("F", C.ITEM_SKIPPED, C.CODE_NOT_ELIGIBLE), ("nobody", C.ITEM_SKIPPED, C.CODE_UNKNOWN_SESSION), ("L", C.ITEM_OFFLOADED, "")]
    assert held == {"c1", "c2"} and live.transcript(ID["c3"]).exists() and live.transcript(ID["d1"]).exists()
    assert "pinned" not in batch_routes.BatchBody.model_fields and "conversations" not in batch_routes.BatchBody.model_fields


def test_an_empty_pin_never_means_no_pin(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    arrange(live, monkeypatch)
    put(monkeypatch, [fork()], IDLE)
    age(live, "d1", 0.1)
    stop_after_planning(monkeypatch, lambda: age(live, "d1", 40))
    batch_routes.start_batch(None, 30, ["F"])
    done, held = outcome(live)
    assert done == [("F", C.ITEM_SKIPPED, C.CODE_CHAIN_CHANGED)] and not held
