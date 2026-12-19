
from __future__ import annotations

from typing import Dict, FrozenSet, Optional, Tuple

import pytest

from src.core.timeline import index_agent_copies as ic
from src.core.timeline import index_agent_ends as ia
from src.core.timeline.model import STATUS_ABANDONED, STATUS_RUNNING

CALL = "toolu_a"
LATER, EARLIER = "2026-12-01T10:00:09.000Z", "2026-12-01T10:00:05.000Z"
PAIRS: Dict[ia.CopyKey, FrozenSet[FrozenSet[int]]] = {(CALL, "main", 10): frozenset({frozenset((1, 2))})}
ORDERS = pytest.mark.parametrize("first_is_one", [True, False])


def _place(file_id: int, first_is_one: bool) -> ia.Place:
    rank = file_id if first_is_one else 3 - file_id
    return (0, "main", f"/x/{rank}.jsonl")


def _runs(first_is_one: bool, agent_one: Optional[str] = None) -> Tuple[ia.Run, ia.Run]:
    return (ia.Run(1, 1, "t1", CALL, agent_one, 10, None, _place(1, first_is_one)), ia.Run(2, 2, "t2", CALL, None, 10, None, _place(2, first_is_one)))


def _resolved(status: str, at: Optional[str] = None, agent: Optional[str] = None) -> ia.Resolved:
    return ia.Resolved(None if status == STATUS_RUNNING else 1, None if status == STATUS_RUNNING else 50, at, status, False, agent)


@ORDERS
def test_an_abandoned_guess_does_not_beat_a_recorded_end_in_a_related_copy(first_is_one: bool) -> None:
    runs = _runs(first_is_one)
    got = ic.share_between_copies(runs, {1: _resolved("completed", EARLIER), 2: _resolved(STATUS_ABANDONED, LATER)}, PAIRS)
    assert (got[1].status, got[2].status) == ("completed", "completed")


@ORDERS
def test_an_abandoned_guess_is_dropped_when_a_related_copy_holds_an_agent_id(first_is_one: bool) -> None:
    runs = _runs(first_is_one, agent_one="a1")
    got = ic.share_between_copies(runs, {1: _resolved(STATUS_RUNNING, agent="a1"), 2: _resolved(STATUS_ABANDONED, LATER)}, PAIRS)
    assert (got[1].status, got[2].status) == (STATUS_RUNNING, STATUS_RUNNING)
    assert got[2].end_off is None and got[2].ended_at is None


@ORDERS
def test_a_guess_alone_is_still_shared(first_is_one: bool) -> None:
    got = ic.share_between_copies(_runs(first_is_one), {1: _resolved(STATUS_RUNNING), 2: _resolved(STATUS_ABANDONED, LATER)}, PAIRS)
    assert (got[1].status, got[2].status) == (STATUS_ABANDONED, STATUS_ABANDONED)


def _end(file_id: int, first_is_one: bool, status: str = "completed") -> ia.End:
    return ia.End(file_id, 50, "a1", CALL, EARLIER, status, False, ia.SCOPE_ANY, _place(file_id, first_is_one))


@ORDERS
@pytest.mark.parametrize("end_file", [1, 2])
def test_an_end_goes_to_the_run_in_its_own_file_not_the_first_by_path(first_is_one: bool, end_file: int) -> None:
    runs = sorted(_runs(first_is_one), key=ia._launch_order)
    got = ia.assign(runs, [_end(end_file, first_is_one)], {CALL}, set(), {})
    status_by_file: Dict[int, str] = {run.file_id: got[run.rowid].status for run in runs}
    assert status_by_file == {end_file: "completed", 3 - end_file: STATUS_RUNNING}


def test_an_end_in_a_third_file_still_goes_to_the_first_run_by_path() -> None:
    runs = sorted(_runs(True), key=ia._launch_order)
    got = ia.assign(runs, [_end(9, True)], {CALL}, set(), {})
    assert got[runs[0].rowid].status == "completed" and got[runs[1].rowid].status == STATUS_RUNNING
