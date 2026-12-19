
from __future__ import annotations

import time
from pathlib import Path

import pytest

from src.plugins.save.offload import constants as C
from src.plugins.save.offload.eligibility import asleep_blocks
from src.plugins.save.offload import homes as offload_homes
from src.plugins.sdk.session_chains import ChainSnapshot
from src.plugins.save.vault.units import Scanner, Sources
from tests.python.cplugs.save.offload.test_eligibility import ID, evaluator, facts, settle
from tests.python.cplugs.save.vault_helpers import World

DAY = 86400.0


def _asleep_snapshot(idle_days: float, *, archived: bool = False, source: str = "slept_by_user") -> ChainSnapshot:
    return ChainSnapshot(sessions=(facts("S1", ID["d1"], source=source, asleep=True, archived=archived, active=time.time() - idle_days * DAY),),
                         conversation_parents={}, session_parents={})


def _world(tmp_path: Path, idle_days: float) -> World:
    world = World(tmp_path)
    settle(world, [ID["d1"]], age=idle_days * DAY)
    return world


def test_an_asleep_session_idle_31_days_is_offloadable(tmp_path: Path) -> None:
    verdict = evaluator(_world(tmp_path, 31), _asleep_snapshot(31)).session("S1")
    assert verdict is not None and verdict.offloadable and verdict.reasons == ()


def test_an_asleep_session_idle_10_days_stays_blocked_asleep(tmp_path: Path) -> None:
    verdict = evaluator(_world(tmp_path, 10), _asleep_snapshot(10)).session("S1")
    assert verdict is not None and not verdict.offloadable and verdict.reasons == (C.REASON_ASLEEP,)


def test_an_unknown_idle_clock_keeps_an_asleep_holder_blocking() -> None:
    sleeper = facts("S1", ID["d1"], source="slept_by_user", asleep=True)
    assert asleep_blocks(sleeper, None, time.time()) is True
    assert asleep_blocks(facts("S2", ID["d1"]), None, time.time()) is False


def test_an_archived_slept_row_idle_31_days_is_offloadable(tmp_path: Path) -> None:
    verdict = evaluator(_world(tmp_path, 31), _asleep_snapshot(31, archived=True)).session("S1")
    assert verdict is not None and verdict.offloadable


def test_a_husk_with_a_live_claude_process_is_still_in_use(tmp_path: Path) -> None:
    snap = _asleep_snapshot(31, source="pane_dead")
    verdict = evaluator(_world(tmp_path, 31), snap, running=[ID["d1"]]).session("S1")
    assert verdict is not None and not verdict.offloadable and C.REASON_IN_USE in verdict.reasons and C.REASON_ASLEEP not in verdict.reasons


def test_a_transcript_outside_the_main_claude_folder_is_misplaced(tmp_path: Path) -> None:
    world = World(tmp_path)
    relay = tmp_path / "relay-home" / "projects"
    (relay / "-enc").mkdir(parents=True)
    (relay / "-enc" / f"{ID['d1']}.jsonl").write_text("{}\n")
    scanner = Scanner(Sources((world.projects, relay), world.codex, world.state))
    plan = scanner.plan_claude(ID["d1"])
    assert plan is not None
    assert offload_homes.misplaced(plan.files, offload_homes.claude_homes((world.projects, relay))) is not None
    assert offload_homes.misplaced(plan.files, offload_homes.claude_homes((relay, world.projects))) is None
