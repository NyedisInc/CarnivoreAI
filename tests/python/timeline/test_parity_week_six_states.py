
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.core.timeline.parity import Parity
from src.core.timeline.parity_days import REAL, WEEK_DAYS, WEEK_REQUIRED_STATES, DayTally

SIX = ("working", "working_subagent", "question", "finished_unread", "idle", "unknown")
FIRST = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)


def _week(states_by_day) -> Parity:
    counter = Parity(enabled=lambda: True, store_path=lambda: None)
    counter._ensure_loaded()
    for offset, states in enumerate(states_by_day):
        day = (FIRST + timedelta(days=offset)).date().isoformat()
        tally = DayTally(day, transcript_decided=counter.min_comparisons)
        for state in states:
            tally.by_state[state] = 1
        tally.canary[REAL], tally.canary_light[REAL] = 1, 1
        counter._days[day] = tally
    return counter


def test_the_required_set_is_exactly_the_six_transcript_decided_states() -> None:
    assert WEEK_REQUIRED_STATES == frozenset(SIX)
    assert not {"notice", "dead"} & WEEK_REQUIRED_STATES


def test_a_seven_day_window_with_the_six_states_and_no_notice_or_dead_counts() -> None:
    spread = [(SIX[i % 6],) for i in range(WEEK_DAYS - 1)] + [("idle",)]
    spread[0] = ("working", "working_subagent", "question")
    spread[1] = ("finished_unread", "idle", "unknown")
    snapshot = _week(spread).snapshot()
    assert snapshot["days"][0]["counted"] is True, snapshot["days"][0]
    assert snapshot["week_states_missing"] == []


def test_a_week_missing_question_does_not_count() -> None:
    five = [s for s in SIX if s != "question"]
    snapshot = _week([five] + [("idle",)] * (WEEK_DAYS - 1)).snapshot()
    assert snapshot["days"][0]["counted"] is False
    assert snapshot["week_states_missing"] == ["question"]
