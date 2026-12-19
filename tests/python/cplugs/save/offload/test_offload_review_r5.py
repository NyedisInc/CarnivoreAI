"""Review round 5 of #3460: the unpinned bulk paths, running sessions in the daily runs, a running session's refusal text and the card's total.

Reuses the live row L of ``test_retired_conversations.py`` (current conversation c3, retired c2 and c1) through the fixtures of ``test_batch_by_name_pins.py``. Everything lives in tmp_path;
the pid registry and the session snapshot are stubs. Each test says how it goes red.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable

import pytest

from src.plugins.save.offload import batch_card, batch_routes, constants as C
from src.plugins.save.offload.eligibility import ConversationVerdict, SessionVerdict
from src.plugins.save.offload import offload_routes
from src.plugins.save.offload.reason_text import reason_sentence
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk import session_origins as origins
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.save.offload.fleet import store_settings
from tests.python.cplugs.save.offload.test_batch_by_name import offloaded
from tests.python.cplugs.save.offload.test_batch_by_name_pins import fresh_runner, live, stop_l  # noqa: F401
from tests.python.cplugs.save.offload.test_retired_conversations import ID, running, snapshot, world  # noqa: F401
from tests.python.cplugs.save.vault_helpers import World


def age(world: World, name: str, days: float) -> None:
    """Make one conversation's files ``days`` old (retired ones idle for a month, the current one only two days)."""
    stamp = time.time() - days * 86400
    for path in [p for p in world.home.rglob("*") if p.is_file() and ID[name] in str(p)]:
        os.utime(path, (stamp, stamp))


def month_old_retired(world: World) -> None:
    """c1 and c2 idle 40 days, c3 (L's current conversation) 2 days."""
    age(world, "c1", 40)
    age(world, "c2", 40)
    age(world, "c3", 2)


def stop_after_planning(monkeypatch: pytest.MonkeyPatch, change: Callable[[], None]) -> None:
    """Run ``change`` the moment the batch is launched, i.e. after the plan was read and before the first session's turn."""
    real = batch_routes._launch

    def launch(planned: Any, *args: Any) -> Any:
        change()
        return real(planned, *args)

    monkeypatch.setattr(batch_routes, "_launch", launch)


def items() -> list:
    """The latest batch's items as (session, status, code) once it finished."""
    assert batch_routes.RUNNER.join(timeout=60)
    return [(i.session_uuid, i.status, i.code) for i in batch_routes.RUNNER.latest().items]


def test_a_planned_stage_pins_what_it_planned(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Red when ``max_sessions`` plans sessions and then runs them unpinned: L is planned for c1 and c2 only, stops after planning, and c3 (its current one) must not leave with them."""
    month_old_retired(live)
    stop_after_planning(monkeypatch, lambda: stop_l(monkeypatch))
    batch_routes.start_batch(10, 30)
    assert items() == [("L", C.ITEM_SKIPPED, C.CODE_CHAIN_CHANGED)]
    assert live.transcript(ID["c3"]).exists() and not offloaded(live)


def test_the_idle_daily_pins_what_it_planned(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Red when a daily run runs its planned sessions unpinned. L is closed at planning (so its whole chain is planned), then wakes: the old code moved c1 and c2 of the now running row."""
    month_old_retired(live)
    age(live, "c3", 40)
    store_settings(monkeypatch, offloadEnabled=True, offloadIdleDaily=True)
    sdk_snapshot, sdk_running = snapshot(), running()
    closed = SessionFacts("L", "rotated", 1, "local", "stopped", "closed_by_user", False, False, ID["c3"], time.time() - 40 * 86400)
    monkeypatch.setattr(sdk, "read_snapshot", lambda: ChainSnapshot((closed,), sdk_snapshot.conversation_parents, {}))
    monkeypatch.setattr(sdk, "read_running", lambda: RunningScan(frozenset(), 0))

    def wake() -> None:
        monkeypatch.setattr(sdk, "read_snapshot", lambda: sdk_snapshot)
        monkeypatch.setattr(sdk, "read_running", lambda: sdk_running)

    stop_after_planning(monkeypatch, wake)
    batch_routes.start_idle_daily()
    assert [(s, st) for s, st, _ in items()] == [("L", C.ITEM_SKIPPED)]
    assert not offloaded(live) and all(live.transcript(ID[n]).exists() for n in ("c1", "c2", "c3"))


def test_the_idle_daily_does_not_plan_a_running_session(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Red when a running session with old retired conversations is planned by the daily idle run: Joe's ruling is sessions idle 30+ days, and a running session is not idle."""
    month_old_retired(live)
    store_settings(monkeypatch, offloadEnabled=True, offloadIdleDaily=True)
    assert batch_routes.start_idle_daily() is None
    assert batch_routes.RUNNER.latest() is None and not offloaded(live)
    assert batch_routes.start_batch(10, 30).planned == 1
    assert items() == [("L", C.ITEM_OFFLOADED, "")] and offloaded(live) == {ID["c1"], ID["c2"]}


@pytest.mark.parametrize("flag", ["agent_bar", "idle_daily"])
def test_a_daily_run_refuses_a_session_that_is_running_at_its_turn(live: World, monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    """Red when the per-session recheck of either daily run lets a running session through (a session that woke after planning): it is skipped as not eligible and nothing moves."""
    month_old_retired(live)
    store_settings(monkeypatch, offloadEnabled=True, offloadIdleDaily=True, offloadAgentDaily=True)
    monkeypatch.setattr(origins, "unnamed_agent_made", lambda: frozenset({"L"}))
    result = batch_routes.offload_one("L", **{flag: True})
    assert (result.ok, result.code) == (False, C.CODE_NOT_ELIGIBLE) and reason_sentence(C.REASON_LIVE) in result.detail
    assert not offloaded(live)
    assert batch_routes.offload_one("L").ok
    assert offloaded(live) == {ID["c1"], ID["c2"]}


def test_a_running_sessions_refusal_names_its_real_blocker(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Red when the refusal lists the kept conversation's ``current`` and ``in_use``: c2 is not quiet, so the only blocker is ``not_quiet``."""
    age(live, "c1", 40)
    age(live, "c2", 0.1)
    verdict = _verdict(live, monkeypatch)
    assert not verdict.offloadable and verdict.reasons == (C.REASON_NOT_QUIET,) and verdict.keeps == (ID["c3"],)


def _verdict(live: World, monkeypatch: pytest.MonkeyPatch) -> SessionVerdict:
    """L's verdict from a fresh evaluator over the throwaway install."""
    store_settings(monkeypatch, offloadEnabled=True)
    evaluator, _ready = offload_routes.open_install()
    found = evaluator.session("L")
    assert found is not None
    return found


def _conv(name: str, size: int) -> ConversationVerdict:
    """A conversation verdict of ``size`` bytes held by two sessions."""
    return ConversationVerdict(name, True, True, (), size, 1, "p", ("A", "B"), 1.0)


def test_a_conversation_shared_by_two_listed_sessions_counts_once_in_the_total() -> None:
    """Red when the card adds the shared conversation twice: A and B both hold the 2 MB conversation, so the total is 3 MB, not 5 MB (each session still shows its own size)."""
    shared, only_a, only_b = _conv("s", 2 * 1024 ** 2), _conv("a", 1024 ** 2), _conv("b", 0)
    a = SessionVerdict("A" * 8, "a", 1, True, (), (shared, only_a), 3 * 1024 ** 2, 1.0)
    b = SessionVerdict("B" * 8, "b", 1, True, (), (shared, only_b), 2 * 1024 ** 2, 1.0)
    text = batch_card.sentence([a, b])
    assert "(3.0 MB in all)" in text and "3.0 MB" in text.split(" | ")[0] and "2.0 MB" in text.split(" | ")[1]


def test_the_report_package_names_the_script_that_exists() -> None:
    """Red when the package docstring names a path that is not there."""
    from src.plugins.save.offload import e2e

    named = [w.strip("`.,;()") for w in (e2e.__doc__ or "").split() if w.strip("`.,;()").startswith("scripts/")]
    root = Path(__file__).resolve().parents[5]
    assert named and all((root / n).is_file() for n in named), named
