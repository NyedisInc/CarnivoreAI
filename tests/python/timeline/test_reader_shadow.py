
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List

from structlog.testing import capture_logs

from src.core.timeline import reader_shadow as rs
from src.core.timeline.reader_shadow import KnownBugs, ReaderShadows

KNOWN = KnownBugs({"crossed": "the old reader walked past the turn end"})


def _shadows(tmp_path: Path, clock: Any = None, enabled: bool = True) -> ReaderShadows:
    extra = {"clock": clock} if clock is not None else {}
    return ReaderShadows(enabled=lambda: enabled, store_path=lambda: tmp_path / "s.json", every=0.0, **extra)


def _explain(diff: rs.Diff) -> Any:
    return {"end": "crossed", "size": "made_up"}.get(diff.field)


def test_classes_agree_known_and_real(tmp_path: Path) -> None:
    shadows = _shadows(tmp_path)
    same = {"a": {"end": "open"}}
    assert shadows.observe("c", "s1", same, same, KNOWN, _explain).klass == rs.CLASS_AGREE
    known = shadows.observe("c", "s1", same, {"a": {"end": "done"}}, KNOWN, _explain)
    assert known.klass == rs.CLASS_KNOWN and [name for _d, name in known.explained] == ["crossed"]
    undeclared = shadows.observe("c", "s1", {"a": {"size": 1}}, {"a": {"size": 2}}, KNOWN, _explain)
    assert undeclared.klass == rs.CLASS_REAL, "a name the consumer never declared must not excuse a difference"
    mixed = shadows.observe("c", "s1", {"a": {"end": "o"}, "b": {"end": "o"}}, {"a": {"end": "d"}}, KNOWN, _explain)
    assert mixed.klass == rs.CLASS_REAL and {d.field for d in mixed.diffs} == {"end", rs.FIELD_PRESENT}
    day = shadows.snapshot()["days"][0]["consumers"]["c"]
    assert day["classes"] == {"agree": 1, "known": 1, "real": 2} and day["known"] == {"crossed": 2}
    assert day["real_fields"] == {"size": 1, "present": 1}, "only the unexplained differences name a real field"


def test_off_counts_nothing_and_an_empty_pair_is_counted_apart(tmp_path: Path) -> None:
    off = _shadows(tmp_path, enabled=False)
    assert off.observe("c", "s", {"a": {"x": 1}}, {}, KNOWN) is None and not off.due("c", "s") and off.snapshot()["days"] == []
    on = _shadows(tmp_path)
    on.observe("c", "s", {}, {}, KNOWN)
    day = on.snapshot()["days"][0]["consumers"]["c"]
    assert (day["comparisons"], day["empty"]) == (0, 1), "a day of two empty answers must not read as a day of agreement"


def test_the_day_store_is_bounded_and_survives_a_restart(tmp_path: Path) -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    now = {"t": start}
    shadows = ReaderShadows(clock=lambda: now["t"], enabled=lambda: True, store_path=lambda: tmp_path / "s.json", every=0.0,
                            monotonic=iter(range(0, 10**6, 100)).__next__)
    for day in range(rs.MAX_DAYS + 6):
        now["t"] = start + timedelta(days=day)
        for consumer in range(rs.MAX_CONSUMERS + 4):
            shadows.skip(f"consumer{consumer}", "r")
        for name in range(rs.MAX_KEYS + 5):
            shadows.skip("consumer0", f"reason{name}")
    snapshot = shadows.snapshot()
    assert len(snapshot["days"]) == rs.MAX_DAYS
    newest = snapshot["days"][0]["consumers"]
    assert len(newest) <= rs.MAX_CONSUMERS + 1 and rs.OTHER in newest
    skips = newest["consumer0"]["skips"]
    assert len(skips) == rs.MAX_KEYS + 1 and skips[rs.OTHER] == 6, "names past the cap pool under other, none are lost"
    again = ReaderShadows(clock=lambda: now["t"], enabled=lambda: True, store_path=lambda: tmp_path / "s.json", every=0.0)
    assert len(again.snapshot()["days"]) == rs.MAX_DAYS and again.snapshot()["days"][0]["day"] == snapshot["days"][0]["day"]


def test_a_real_mismatch_logs_ids_at_warn_and_never_a_value(tmp_path: Path) -> None:
    shadows = _shadows(tmp_path)
    secret = "the-private-words"
    with capture_logs() as logs:
        shadows.observe("c", "conv1", {"agent1": {"end": secret}}, {"agent1": {"end": "other"}}, KnownBugs())
        shadows.observe("c", "conv1", {"agent1": {"end": secret}}, {"agent1": {"end": "other"}}, KnownBugs())
    real: List[dict] = [entry for entry in logs if entry["event"] == "timeline_reader_shadow_real"]
    assert len(real) == 1, "the same disagreement of a subject is logged once"
    assert real[0]["log_level"] == "warning" and real[0]["keys"] == ["agent1"] and real[0]["fields"] == ["end"]
    assert secret not in repr(real) and secret not in repr(shadows.snapshot())


def test_sampling_books_a_subject_once_per_interval(tmp_path: Path) -> None:
    ticks = iter([0.0, 10.0, 61.0, 62.0])
    shadows = ReaderShadows(enabled=lambda: True, store_path=lambda: None, every=60.0, monotonic=lambda: next(ticks))
    assert [shadows.due("c", "s") for _ in range(3)] == [True, False, True]
