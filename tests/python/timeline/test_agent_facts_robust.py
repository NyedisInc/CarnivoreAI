
from __future__ import annotations

from pathlib import Path

import structlog

from src.core.timeline.agent_facts import AgentFacts
from tests.python.timeline.test_agent_states_parked import parked_rig, row_of
from tests.python.timeline.test_resumed_agent_read_time import at


def broken(agent: str) -> bool:
    raise OSError("process table unreadable")


def test_a_check_that_raises_reads_unmeasured_and_the_read_succeeds(tmp_path: Path) -> None:
    row = row_of(parked_rig(tmp_path), at(200), AgentFacts(parked_alive=broken))
    assert row["status"] == "unknown" and row["status_reason"] == "parked_unmeasured"


def test_the_failure_is_logged_once_by_class_and_never_with_text(tmp_path: Path) -> None:
    facts = AgentFacts(parked_alive=broken)
    with structlog.testing.capture_logs() as logs:
        assert [facts.verdict(a) for a in ("a1", "a2", "a3")] == [None, None, None]
    failed = [entry for entry in logs if entry["event"] == "timeline_parked_check_failed"]
    assert len(failed) == 1 and failed[0]["error"] == "OSError" and "unreadable" not in str(failed[0])


def test_a_check_that_answers_after_failing_still_counts(tmp_path: Path) -> None:
    calls = []

    def flaky(agent: str) -> bool:
        calls.append(agent)
        if len(calls) == 1:
            raise ValueError("once")
        return True

    facts = AgentFacts(parked_alive=flaky)
    assert [facts.verdict("a1"), facts.verdict("a2")] == [None, True]
