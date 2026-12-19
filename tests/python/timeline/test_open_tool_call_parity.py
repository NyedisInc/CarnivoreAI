
from __future__ import annotations

from pathlib import Path

from tests.python.timeline.fold_fixtures import NO_SKIP, assistant, build, call, differences, result, user


def test_an_unanswered_tool_call_is_reported_with_its_time_by_both_readers(tmp_path: Path) -> None:
    case = build(tmp_path, "open", [user(1, "go"), assistant(5, [call("t1", "Bash")])])
    got, legacy = case.fold(), case.legacy()
    assert legacy.open_tool_call == ("Bash", got.open_tool_call[1]) and got.open_tool_call == ("Bash", legacy.open_tool_call[1])
    assert got.open_tool_call[1] is not None
    assert differences(got, legacy, NO_SKIP) == []


def test_an_answered_call_and_a_blocking_call_are_not_open_in_either_reader(tmp_path: Path) -> None:
    answered = build(tmp_path, "answered", [user(1, "go"), assistant(5, [call("t1", "Bash")]), result(9, "t1")])
    asking = build(tmp_path, "asking", [user(1, "go"), assistant(5, [call("t2", "AskUserQuestion")])])
    for case in (answered, asking):
        got, legacy = case.fold(), case.legacy()
        assert got.open_tool_call is None and legacy.open_tool_call is None
        assert differences(got, legacy, NO_SKIP) == []


def test_a_sidechain_call_after_the_main_call_matches_the_legacy_reader(tmp_path: Path) -> None:
    side = assistant(9, [call("s1", "Grep")], isSidechain=True)
    case = build(tmp_path, "side", [user(1, "go"), assistant(5, [call("t1", "Bash")]), side])
    assert differences(case.fold(), case.legacy(), NO_SKIP) == []
