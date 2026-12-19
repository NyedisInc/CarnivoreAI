
from __future__ import annotations

from typing import AbstractSet, Dict, List, NamedTuple, Optional, Tuple

import pytest

from tests.python.timeline import order_matrix as om
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.order_matrix import MAIN, Step, end, human, launch, send, sync
from tests.python.timeline.test_t14f_order_matrix import SCENARIOS

A, X = "a5555555555555555", "a1111111111111111"
F, G = "aspawner0000000001", "aspawner0000000003"
CONV2 = "c0000099-0000-4000-9000-000000000002"
PARKED = support.PARKED_NOTE


class Case(NamedTuple):

    steps: List[Step]
    expect: Optional[List[Tuple[str, str]]]
    clock: Optional[List[int]] = None
    inherited: AbstractSet[int] = frozenset()


_SKEW_STEPS = human() + launch(MAIN, "toolu_L", A) + end(A) + human(F) + launch(F, "toolu_r2", A) + end(A, "failed", "toolu_r2")
_TWO_RUNS = [("toolu_L", "completed"), ("toolu_r2", "failed")]

CASES: Dict[str, Case] = {
    "equal_ts_two_resume_files": Case(human() + human(F) + human(G) + launch(F, "toolu_f", A) + launch(G, "toolu_g", A) + end(A, "failed"),
                                      [("toolu_f", "running"), ("toolu_g", "failed")], [0, 1000, 1000, 2000, 2000, 2000, 2000, 9000]),
    "skew_resume_within_2s_after_end": Case(_SKEW_STEPS, _TWO_RUNS, [0, 1000, 1500, 10000, 11000, 11500, 11600, 20000]),
    "skew_resume_2_5s_after_end": Case(_SKEW_STEPS, _TWO_RUNS, [0, 1000, 1500, 10000, 11000, 12500, 12600, 20000]),
    "parked_after_resume": Case(human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + send(MAIN, "toolu_S", A)
                                + end(A, tool_use="toolu_S", extra=PARKED), None),
    "parked_rule_c_then_launch": Case(human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + end(A, tool_use="toolu_r2", extra=PARKED)
                                      + human(F) + launch(F, "toolu_r2", A), None),
    "sync_own_then_resume_failed": Case(human() + human(F) + sync(F, "toolu_1", "out", {"agentId": X, "status": "completed"})
                                        + send(MAIN, "toolu_s1", X) + end(X, "failed", "toolu_s1"), [("toolu_1", "failed")]),
    "interleaved_three_files": Case(human() + human(F) + launch(F, "toolu_a", A) + launch(F, "toolu_x", X) + end(X, tool_use="toolu_x")
                                    + send(MAIN, "toolu_s", A) + end(A, "completed", "toolu_a") + human(G) + launch(G, "toolu_r", X)
                                    + end(A, "failed", "toolu_s") + end(X, "killed", "toolu_r"),
                                    [("toolu_a", "failed"), ("toolu_r", "killed"), ("toolu_x", "completed")]),
    "inherited_head": Case(human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + human() + send(MAIN, "toolu_S", A)
                           + end(A, "killed", "toolu_S") + human(F) + launch(F, "toolu_r2", A) + end(A, "failed", "toolu_r2"),
                           [("toolu_L", "killed"), ("toolu_r2", "failed")], None, frozenset(range(4))),
}


def _options(case: Case) -> dict:
    return {"clock": dict(enumerate(case.clock)) if case.clock else None, "inherited": case.inherited}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_rows_are_the_same_in_every_delivery_order_reset_and_removal(name: str) -> None:
    case = CASES[name]
    assert om.differing(case.steps, **_options(case)) == {}


@pytest.mark.parametrize("name", sorted(n for n, c in CASES.items() if c.expect is not None))
def test_the_rows_read_what_the_transcript_says(name: str) -> None:
    case = CASES[name]
    assert om.deliver_all(case.steps, range(len(case.steps)), **_options(case)).agents() == sorted(case.expect or [])


def test_a_second_conversation_in_the_same_db_changes_nothing() -> None:
    steps, _ = SCENARIOS["r4_4_task_resumes_in_F_and_G"]
    solo = om.deliver_all(steps, range(len(steps))).rows()
    one = om.Rig()
    two = om.Rig(conn=one.conn, conv=CONV2)
    reverse = [i for name in om.files_of(steps)[::-1] for i, s in enumerate(steps) if s.file == name]
    for mine, theirs in zip(range(len(steps)), reverse):
        one.deliver(mine, steps[mine])
        two.deliver(theirs, steps[theirs])
    two.reset(F)
    assert one.rows() == solo
