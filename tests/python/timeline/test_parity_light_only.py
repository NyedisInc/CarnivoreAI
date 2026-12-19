
from __future__ import annotations

from src.core.timeline.parity import CF_DIFFER, CLASS_REAL, LIGHT_ONLY_FIELD, Comparison, Parity
from src.core.timeline.parity_days import DayTally


def test_a_light_only_real_mismatch_is_named_in_the_day_tally() -> None:
    counter = Parity(enabled=lambda: True, store_path=lambda: None)
    tally = DayTally("2026-11-23")
    result = Comparison(("turn_end_at", "queued_reinvoke"), True, CF_DIFFER, "transcript", CLASS_REAL)
    counter._count(tally, "ses_1", result, "idle", 10, False)
    assert tally.classes[CLASS_REAL] == 1
    assert dict(tally.real_fields) == {LIGHT_ONLY_FIELD: 1}
