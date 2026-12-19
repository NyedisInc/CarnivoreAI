
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, FrozenSet, Optional

from src.core.timeline import reader_shadow as rs, shadow_subagents as sub
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV


def _thread(task: str, status: str, agent: Optional[str]) -> Dict[str, Any]:
    return {"kind": "agent", "task_id": task, "tool_use_id": task, "status": status, "end_off": None if status == "running" else 15,
            "start_off": 10, "agent_id": agent, "parked": False, "file_key": "main"}


def _compare(tmp_path: Path, thread: Dict[str, Any], on_disk: Optional[FrozenSet[str]]) -> Dict[str, Any]:
    shadows = support.shadows(tmp_path)
    old = SimpleNamespace(state="ok", subagents=[], counts=SimpleNamespace(total=0, listed=0))
    sub.compare(shadows, CONV, old, {"threads": [thread]}, {}, on_disk=on_disk)
    return shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]


def test_a_thread_whose_agent_file_is_gone_is_known_not_real(tmp_path: Path) -> None:
    day = _compare(tmp_path, _thread("toolu_a", "completed", "a1"), frozenset())
    assert day["classes"] == {rs.CLASS_KNOWN: 1} and day["known"] == {sub.BUG_FILE_MISSING: 1} and day["real_fields"] == {}


def test_an_agent_whose_file_exists_but_is_unlisted_stays_real(tmp_path: Path) -> None:
    day = _compare(tmp_path, _thread("toolu_a", "completed", "a1"), frozenset({"a1"}))
    assert day["classes"] == {rs.CLASS_REAL: 1}


def test_unknown_disk_state_excuses_nothing(tmp_path: Path) -> None:
    assert _compare(tmp_path, _thread("toolu_a", "completed", "a1"), None)["classes"] == {rs.CLASS_REAL: 1}


def test_a_rejected_call_that_never_ran_is_known_not_real(tmp_path: Path) -> None:
    day = _compare(tmp_path, _thread("toolu_bad", "failed", None), frozenset())
    assert day["classes"] == {rs.CLASS_KNOWN: 1} and day["known"] == {sub.BUG_NEVER_RAN: 1}


def test_a_running_thread_with_no_agent_id_is_a_pending_launch_not_a_never_ran_call(tmp_path: Path) -> None:
    day = _compare(tmp_path, _thread("toolu_x", "running", None), frozenset())
    assert rs.CLASS_REAL not in day["classes"] and day["excluded"] == {"launch_pending": 1} and day["known"] == {}, day


def test_a_cancelled_call_that_never_ran_is_known_and_a_stopped_one_needs_no_file_beside_it(tmp_path: Path) -> None:
    (tmp_path / "c").mkdir()
    (tmp_path / "s").mkdir()
    cancelled = _compare(tmp_path / "c", _thread("toolu_c", "cancelled", None), frozenset())
    assert cancelled["known"] == {sub.BUG_NEVER_RAN: 1}
    assert _compare(tmp_path / "s", _thread("toolu_s", "stopped", None), frozenset())["known"] == {sub.BUG_NEVER_RAN: 1}
