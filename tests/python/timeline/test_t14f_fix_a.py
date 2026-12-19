
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import pytest

from src.core.subagents.reader import CLOCK_SKEW as READER_SKEW
from src.core.timeline import index_read, model
from src.core.timeline import shadow_subagents as sub
from src.core.timeline.reader_shadow import CLASS_KNOWN, CLASS_REAL
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.t14x_support import CONV, _stamp
from tests.python.timeline.test_shadow_subagents import _day
from tests.python.timeline.test_t14f_nested_end import TwoFiles

X = "a6666666666666666"
SYNC_RESULT_RECORD = 3


def resumed_after_its_own_end(tmp_path: Path) -> Dict[str, Any]:
    rig = TwoFiles(tmp_path)
    rig.feed("main", "human")
    rig.feed("agent", "human")
    rig.feed("agent", "call", "Agent", "toolu_x", subagent_type="general-purpose")
    rig.feed("agent", "result", "toolu_x", f"done. agentId: {X}", {"status": "completed", "agentId": X})
    rig.feed("agent", "call", "SendMessage", "toolu_s", to=X, message="one more thing")
    rig.feed("agent", "result", "toolu_s", "queued", {"success": True})
    rows = index_read.thread_rows(tmp_path, CONV)
    assert rows is not None
    return rows


def old_row(activity: str) -> Tuple[Any, Any]:
    row = SimpleNamespace(id=X, status="unknown", status_reason="process_restarted", end_status=None, last_activity_at=activity, started_at=None)
    return SimpleNamespace(subagents=[row], counts=SimpleNamespace(total=1, listed=1)), row


@pytest.mark.parametrize("gap_s, want", [(3600, CLASS_REAL), (1, CLASS_KNOWN)], ids=["activity_an_hour_after_the_end", "activity_within_skew"])
def test_a_nested_end_is_excused_only_when_it_is_not_older_than_the_agents_last_activity(tmp_path: Path, gap_s: int, want: str) -> None:
    rows = resumed_after_its_own_end(tmp_path / "idx")
    (thread,) = [t for t in rows["threads"] if t["kind"] == "agent"]
    assert thread["status"] == "completed"
    ended = datetime.fromisoformat(_stamp(SYNC_RESULT_RECORD).replace("Z", "+00:00"))
    result, _ = old_row((ended + timedelta(seconds=gap_s)).isoformat())
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {X: "toolu_x"}, frozenset({X}))
    assert _day(shadows)["classes"] == {want: 1}


def test_the_thread_row_carries_the_time_of_its_chosen_end(tmp_path: Path) -> None:
    rows = resumed_after_its_own_end(tmp_path)
    (thread,) = [t for t in rows["threads"] if t["kind"] == "agent"]
    assert thread.get("ended_at") == _stamp(SYNC_RESULT_RECORD)


def test_the_index_skew_is_the_readers() -> None:
    assert model.CLOCK_SKEW == READER_SKEW
