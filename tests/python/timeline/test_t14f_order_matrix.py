
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pytest

from src.core.timeline import index
from tests.python.timeline import order_matrix as om
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.order_matrix import MAIN, Step, end, human, launch, send, shell, sync

A, X, N = "a5555555555555555", "a1111111111111111", "anested00000000002"
F, G = "aspawner0000000001", "aspawner0000000003"
PARKED = support.PARKED_NOTE

SCENARIOS: Dict[str, Tuple[List[Step], Optional[List[Tuple[str, str]]]]] = {
    "r4_1a_sendmessage_resume_launch_in_main": (human() + launch(MAIN, "toolu_L", A) + end(A) + send(MAIN, "toolu_S", A) + end(A, "failed", "toolu_S"),
                                                [("toolu_L", "failed")]),
    "r4_1b_sendmessage_resume_launch_in_F": (human() + launch(F, "toolu_L", A) + end(A, tool_use="toolu_L") + send(MAIN, "toolu_S", A)
                                             + end(A, "failed", "toolu_S"), [("toolu_L", "failed")]),
    "r4_2_task_resume_run2_in_F": (human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A)
                                   + end(A, "failed", "toolu_r2"), [("toolu_L", "completed"), ("toolu_r2", "failed")]),
    "r4_3_two_task_resumes_in_F": (human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A)
                                   + end(A, "failed", "toolu_r2") + launch(F, "toolu_r3", A) + end(A, "killed", "toolu_r3"),
                                   [("toolu_L", "completed"), ("toolu_r2", "failed"), ("toolu_r3", "killed")]),
    "r4_4_task_resumes_in_F_and_G": (human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A)
                                     + end(A, "failed", "toolu_r2") + launch(G, "toolu_r3", A) + end(A, "killed", "toolu_r3"),
                                     [("toolu_L", "completed"), ("toolu_r2", "failed"), ("toolu_r3", "killed")]),
    "r4_5_run1_in_G_resume_in_F": (human() + launch(G, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A)
                                   + end(A, "failed", "toolu_r2"), [("toolu_L", "completed"), ("toolu_r2", "failed")]),
    "r4_6_task_resume_then_sendmessage": (human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A)
                                          + end(A, "failed", "toolu_r2") + send(MAIN, "toolu_S", A) + end(A, "killed", "toolu_S"),
                                          [("toolu_L", "completed"), ("toolu_r2", "killed")]),
    "r4_8_duplicate_notice": (human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A)
                              + end(A, "failed", "toolu_r2") + end(A, "failed", "toolu_r2"), [("toolu_L", "completed"), ("toolu_r2", "failed")]),
    "r4_10_unrelated_ends": (human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + end("a9999999999999900", tool_use="toolu_x0")
                             + end("a9999999999999901", tool_use="toolu_x1") + launch(F, "toolu_r2", A) + end(A, "failed", "toolu_r2"),
                             [("toolu_L", "completed"), ("toolu_r2", "failed")]),
    "r4_11_resume_launch_never_indexed": (human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + end(A, "failed", "toolu_r2"),
                                          [("toolu_L", "completed")]),
    "r2_A_own_end_vs_main_killed": (human() + human(F) + sync(F, "toolu_r1") + end(X, "killed", "toolu_r1"), [("toolu_r1", "done")]),
    "r2_own_ladder": (human() + launch(MAIN, "toolu_r1", X) + end(X, tool_use="toolu_r1") + human(F) + launch(F, "toolu_r2", X)
                      + end(X, "killed", "toolu_r2"), [("toolu_r1", "completed"), ("toolu_r2", "killed")]),
    "r2_B_reset_then_unrelated_ends": (human() + human(F) + launch(F, "toolu_n1", X) + end(X, tool_use="toolu_n1")
                                       + [s for i in range(3) for s in end(f"b{i:016x}", tool_use=f"toolu_x{i}")], [("toolu_n1", "completed")]),
    "r2_D_no_tool_use_id_task_resume": (human() + human(F) + launch(F, "toolu_r1", X) + launch(F, "toolu_r2", X) + end(X),
                                        [("toolu_r1", "running"), ("toolu_r2", "completed")]),
    "r3_F_bare_own_end_vs_killed": (human() + human(F) + launch(F, "toolu_b1", X) + [Step(F, "result", ("toolu_b1", "Error: the agent was stopped"))]
                                    + end(X, "killed", "toolu_b1"), None),
    "t14f_task_resume_live_vs_replay": (human() + human(F) + launch(F, "toolu_r1", X) + end(X, "killed", "toolu_r1") + launch(F, "toolu_r2", X)
                                        + end(X, "completed", "toolu_r2"), [("toolu_r1", "killed"), ("toolu_r2", "completed")]),
    "probe2_sync_run1_then_run2_running": (human() + end(X, "killed", "toolu_r1") + human(F) + sync(F, "toolu_r1") + launch(F, "toolu_r2", X),
                                           [("toolu_r1", "done"), ("toolu_r2", "running")]),
    "nested_with_tool_use_id": (human() + human(F) + launch(F, "toolu_nested", N) + end(N, tool_use="toolu_nested"), [("toolu_nested", "completed")]),
    "nested_agent_id_only": (human() + human(F) + launch(F, "toolu_nested", N) + end(N), [("toolu_nested", "completed")]),
    "nested_shell_end_never_closes_agent": (human() + human(F) + launch(F, "toolu_nested", N) + shell(MAIN, "toolu_sh", "sh1")
                                            + end("sh1", tool_use="toolu_sh") + end("unrelated9"), [("toolu_nested", "running")]),
    "nested_known_shell_shares_no_id": (human() + shell(MAIN, "toolu_sh", "sh2") + human(F) + launch(F, "toolu_nested", N)
                                        + end("sh2", tool_use="toolu_sh"), [("toolu_nested", "running")]),
    "r1_120_nested_paired_notices": (human() + [s for i in range(120) for s in end(f"a{i:016x}", tool_use=f"toolu_{i:04d}") * 2]
                                     + human(F) + [s for i in range(120) for s in launch(F, f"toolu_{i:04d}", f"a{i:016x}")],
                                     [(f"toolu_{i:04d}", "completed") for i in range(120)]),
    "r1_agent_id_waits_for_result": (human() + end(N) + human(F) + om.call_only(F, "toolu_nested") + om.launch_result(F, "toolu_nested", N),
                                     [("toolu_nested", "completed")]),
    "r1_parked_then_real": (human() + end(N, tool_use="toolu_nested", extra=PARKED) + human(F) + launch(F, "toolu_nested", N)
                            + end(N, "completed", "toolu_nested"), [("toolu_nested", "completed")]),
    "r1_parked_only": (human() + human(F) + launch(F, "toolu_nested", N) + end(N, tool_use="toolu_nested", extra=PARKED), None),
    "same_file_task_resume_no_ids": (human() + launch(MAIN, "toolu_a", A) + end(A) + launch(MAIN, "toolu_c", A, tool="Task") + end(A, "failed"),
                                     [("toolu_a", "completed"), ("toolu_c", "failed")]),
    "sync_result_names_agent_then_main_resume": (human() + human(F) + sync(F, "toolu_1", "agent output", {"agentId": X, "status": "completed"})
                                                 + send(MAIN, "toolu_s1", X) + end(X, "killed", "toolu_s1"),
                                                 [("toolu_1", "killed")]),
    "resume_end_no_id_then_sendmessage_main": (human() + launch(MAIN, "toolu_launch", A) + end(A) + send(MAIN, "toolu_send", A)
                                               + end(A, "failed", "toolu_send"), [("toolu_launch", "failed")]),
    "resume_end_no_id_then_sendmessage_F": (human() + human(F) + launch(F, "toolu_launch", A) + end(A) + send(MAIN, "toolu_send", A)
                                            + end(A, "failed", "toolu_send"), [("toolu_launch", "failed")]),
    "resume_end_send_from_spawner_file": (human() + human(F) + launch(F, "toolu_launch", A) + end(A, tool_use="toolu_launch")
                                          + send(F, "toolu_send", A) + end(A, "failed", "toolu_send"), [("toolu_launch", "failed")]),
}


def _parked_flags(steps: Sequence[Step]) -> List[int]:
    return [r[7] for r in om.deliver_all(steps, range(len(steps))).rows() if r[1] == "agent"]


@pytest.mark.parametrize("spacing", sorted(om.SPACINGS))
@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_the_rows_are_the_same_in_every_delivery_order_and_after_every_reset(name: str, spacing: str) -> None:
    steps, _ = SCENARIOS[name]
    assert om.differing(steps, clock=om.spaced(steps, om.SPACINGS[spacing])) == {}


@pytest.mark.parametrize("name", sorted(n for n, (_, want) in SCENARIOS.items() if want is not None))
def test_the_rows_read_what_the_transcript_says(name: str) -> None:
    steps, want = SCENARIOS[name]
    assert om.deliver_all(steps, range(len(steps))).agents() == sorted(want or [])


def test_a_parked_only_end_marks_the_run_parked_and_open() -> None:
    steps, _ = SCENARIOS["r1_parked_only"]
    assert om.deliver_all(steps, range(len(steps))).agents() == [("toolu_nested", "running")]
    assert _parked_flags(steps) == [1]


def test_a_bare_own_result_outranks_main_killed_notice() -> None:
    steps, _ = SCENARIOS["r3_F_bare_own_end_vs_killed"]
    (row,) = [r for r in om.deliver_all(steps, range(len(steps))).rows() if r[1] == "agent"]
    assert row[4] != "killed" and row[6] == F


def test_a_reset_of_the_spawner_file_then_a_duplicate_notice_gives_the_fresh_rows() -> None:
    base, _ = SCENARIOS["r4_2_task_resume_run2_in_F"]
    steps = base + end(A, "failed", "toolu_r2")
    rig = om.deliver_all(steps, range(len(base)))
    rig.reset(F)
    om.deliver_all(steps, [len(base)], rig)
    om.deliver_all(steps, [i for i, s in enumerate(base) if s.file == F], rig)
    assert rig.rows() == om.deliver_all(steps, range(len(steps))).rows()


def test_a_removed_spawner_file_that_returns_closes_its_runs_again() -> None:
    steps, want = SCENARIOS["nested_with_tool_use_id"]
    rig = om.deliver_all(steps, range(len(steps)))
    rig.reset(F)
    rig.gone(F)
    om.deliver_all(steps, [i for i, s in enumerate(steps) if s.file == F], rig)
    index.advance(rig.conn, rig.ids[F], 9999, None)
    assert rig.agents() == want


@pytest.mark.parametrize("when", ["before_agent_file", "after_agent_file"])
def test_a_removed_main_keeps_its_ends_whichever_file_was_indexed_first(when: str) -> None:
    steps, want = SCENARIOS["r4_1b_sendmessage_resume_launch_in_F"]
    main = [i for i, s in enumerate(steps) if s.file == MAIN]
    other = [i for i, s in enumerate(steps) if s.file != MAIN]
    rig = om.deliver_all(steps, main)
    if when == "before_agent_file":
        rig.gone(MAIN)
        om.deliver_all(steps, other, rig)
    else:
        om.deliver_all(steps, other, rig)
        rig.gone(MAIN)
    assert rig.agents() == want


def test_a_spawner_file_removed_before_it_is_indexed_changes_nothing() -> None:
    steps, want = SCENARIOS["r4_11_resume_launch_never_indexed"]
    rig = om.deliver_all(steps, range(len(steps)))
    rig.gone(F)
    assert rig.agents() == want


def test_the_matrix_tries_every_order_it_promises(tmp_path: Path) -> None:
    steps, _ = SCENARIOS["r4_4_task_resumes_in_F_and_G"]
    names = list(om.orders(steps))
    assert sum(n.startswith("files:") for n in names) == 6 and sum(n.startswith("slices2:") for n in names) == 90
    assert sum(n.startswith("slices3:") for n in names) == om.MAX_INTERLEAVINGS
    every = om.matrix(steps)
    assert {n for n in every if n.startswith("reset:") and "@" not in n} == {"reset:main", f"reset:{F}", f"reset:{G}"}
    assert {n.split("@")[0] for n in every if "@" in n} == {"reset:main", f"reset:{F}", f"reset:{G}", "goneback:main", f"goneback:{F}", f"goneback:{G}"}
