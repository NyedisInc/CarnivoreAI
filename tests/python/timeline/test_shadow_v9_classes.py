
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

import pytest

from src.core.timeline import shadow_agent_proofs as proofs, shadow_subagents as sub
from src.core.timeline.reader_shadow import CLASS_GAP, CLASS_KNOWN, CLASS_REAL
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV

CALL = "toolu_lost"


def _thread(status: str = "abandoned", agent: Optional[str] = None, started: str = "2026-05-15T14:25:29.901Z") -> Dict[str, Any]:
    return {"kind": "agent", "task_id": CALL, "tool_use_id": CALL, "agent_id": agent, "start_off": 5, "end_off": None if status == "running" else 9, "status": status,
            "file_key": "main", "end_file_key": None if status == "running" else "main", "parked": False, "inherited": False, "ended_at": "2026-05-15T14:31:00.000Z",
            "started_at": started}


def _old(agent: str, status: str = "unknown", reason: str = "silent", started: str = "2026-05-15T14:25:29.904Z") -> SimpleNamespace:
    return SimpleNamespace(id=agent, status=status, status_reason=reason, end_status=None, last_activity_at="2026-05-15T14:26:24Z", started_at=started)


def _compare(tmp_path: Path, rows: list, threads: list, on_disk: Any = frozenset({"a1"}), total: Optional[int] = None) -> Dict[str, Any]:
    shadows = support.shadows(tmp_path)
    result = SimpleNamespace(subagents=rows, counts=SimpleNamespace(total=len(rows) if total is None else total, listed=len(rows)), state="ok")
    sub.compare(shadows, CONV, result, {"threads": threads, "todo": None}, {}, on_disk=on_disk)
    return shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]


@pytest.mark.parametrize("status", ["abandoned", "stopped"])
def test_the_two_halves_of_one_unrecorded_launch_are_a_declared_gap(tmp_path: Path, status: str) -> None:
    day = _compare(tmp_path, [_old("a1")], [_thread(status)])
    assert day["classes"] == {CLASS_GAP: 1} and day["gaps"] == {sub.GAP_UNRECORDED: 2} and day["real_fields"] == {}, day


def test_an_old_agent_with_no_thread_and_no_call_near_it_is_real(tmp_path: Path) -> None:
    day = _compare(tmp_path, [_old("a1", started="2026-05-15T20:00:00.000Z")], [_thread()])
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {"present": 1}, day


@pytest.mark.parametrize("status", ["abandoned", "stopped"])
def test_a_call_that_ended_without_a_result_and_has_no_file_never_ran(tmp_path: Path, status: str) -> None:
    day = _compare(tmp_path, [], [_thread(status)])
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {proofs.BUG_NEVER_RAN: 1}, day


def test_an_old_inline_agent_that_completed_is_a_declared_bug(tmp_path: Path) -> None:
    day = _compare(tmp_path, [], [_thread("completed")], on_disk=frozenset())
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {proofs.BUG_INLINE_UNLISTED: 1}, day


def test_nothing_is_excused_while_the_folder_listing_is_unknown(tmp_path: Path) -> None:
    day = _compare(tmp_path, [], [_thread("completed")], on_disk=None)
    assert day["classes"] == {CLASS_REAL: 1}, day


def test_pair_unjoined_uses_each_side_once_and_the_nearest_start() -> None:
    threads = {"c1": _thread(started="2026-05-15T14:00:00.000Z"), "c2": _thread(started="2026-05-15T14:00:01.000Z")}
    olds = {"a1": "2026-05-15T14:00:00.003Z", "a2": "2026-05-15T14:00:01.004Z", "a3": "2026-05-15T15:00:00.000Z"}
    assert proofs.pair_unjoined(threads, olds) == {"c1": "a1", "c2": "a2"}
    assert proofs.pair_unjoined({"c1": _thread(started="2026-05-15T14:00:00.000Z")}, {"a3": "2026-05-15T15:00:00.000Z"}) == {}


def test_an_old_agent_is_paired_even_when_the_old_listing_is_capped(tmp_path: Path) -> None:
    day = _compare(tmp_path, [_old("a1")], [_thread()], total=500)
    assert day["classes"] == {CLASS_GAP: 1} and day["gaps"] == {sub.GAP_UNRECORDED: 1} and day["real_fields"] == {}, day
