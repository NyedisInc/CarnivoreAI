
from __future__ import annotations

from typing import Dict, List, Tuple

import pytest

from tests.python.timeline import order_matrix as om
from tests.python.timeline.order_matrix import MAIN, Step, call_only, end, human, launch_result, sync
from tests.python.timeline.t14x_support import Script

A, F = "a5555555555555555", "aspawner0000000001"
CALL = "toolu_c"
TURN_END = [Step(MAIN, "feed", ({"type": "system", "subtype": "turn_duration", "durationMs": 5},))]

FINISHED = {"agentId": A, "status": "completed", "agentType": "general-purpose"}

SCENARIOS: Dict[str, Tuple[List[Step], List[Tuple[str, str]]]] = {
    "call_prompt_then_launch_result": (human() + call_only(MAIN, CALL) + human() + launch_result(MAIN, CALL, A), [(CALL, "running")]),
    "call_turn_end_then_launch_result": (human() + call_only(MAIN, CALL) + TURN_END + launch_result(MAIN, CALL, A), [(CALL, "running")]),
    "launch_result_before_its_call_then_prompt": (human() + launch_result(MAIN, CALL, A) + call_only(MAIN, CALL) + human(), [(CALL, "running")]),
    "call_completed_notice_no_result_then_prompt": (human() + call_only(MAIN, CALL) + end(A, "completed", CALL) + human(), [(CALL, "completed")]),
    "finished_call_written_again_then_prompt": (human() + sync(MAIN, CALL, "done", FINISHED) + call_only(MAIN, CALL) + human(), [(CALL, "completed")]),
    "spawner_file_call_prompt_then_launch_result": (human() + human(F) + call_only(F, CALL) + human(F) + launch_result(F, CALL, A), [(CALL, "running")]),
    "spawner_file_call_then_main_notice_after_prompt": (human() + human(F) + call_only(F, CALL) + human(F) + end(A, "completed", CALL), [(CALL, "completed")]),
    "nothing_else_known_stays_abandoned": (human() + call_only(MAIN, CALL) + human(), [(CALL, "abandoned")]),
}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_the_rows_read_as_the_records_say_in_one_piece(name: str) -> None:
    steps, want = SCENARIOS[name]
    assert om.deliver_all(steps, range(len(steps))).agents() == want


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_the_rows_are_equal_in_any_pieces_and_file_orders(name: str) -> None:
    steps, _ = SCENARIOS[name]
    assert om.differing(steps) == {}


def test_a_call_that_already_has_its_result_is_never_remembered_as_open() -> None:
    for early in (True, False):
        script = Script()
        script.human()
        if early:
            script.result(CALL, "ok", {"isAsync": True, "status": "async_launched", "agentId": A})
            script.call("Agent", CALL, subagent_type="general-purpose")
        else:
            script.call("Agent", CALL, subagent_type="general-purpose")
            script.result(CALL, "ok", {"isAsync": True, "status": "async_launched", "agentId": A})
            script.call("Agent", CALL, subagent_type="general-purpose")
        assert [e for e in script.human("next") if e.kind.value == "subagent_end"] == [], early
    assert MAIN == "main"
