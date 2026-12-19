
from __future__ import annotations

from pathlib import Path

from src.core.attention.transcript_facts import FACTS_NO_RECORD
from tests.python.timeline.fold_fixtures import NO_SKIP, assistant, at, build, differences, enqueue, esc, pad, turn_end, user


def test_newest_activity_ignores_a_trailing_bookkeeping_record_like_the_legacy_reader(tmp_path: Path) -> None:
    records = [user(1, "go"), assistant(5, [{"type": "text", "text": "done"}], stop="end_turn"),
               {"type": "custom-title", "customTitle": "renamed", "timestamp": at(60)}]
    case = build(tmp_path, "activity", records)
    got, legacy = case.fold(), case.legacy()
    assert legacy.newest_activity_at is not None and legacy.newest_activity_at < legacy.newest_append_at
    assert got.newest_activity_at == legacy.newest_activity_at
    assert differences(got, legacy, NO_SKIP) == []


def _stale_turn_end_file(tmp_path: Path, name: str, pending: int, tail_record: dict):
    records = [user(1, "go"), turn_end(2, pending=pending)] + [pad(10 + i, i) for i in range(60)] + [tail_record]
    return build(tmp_path, name, records)


def test_queued_reinvoke_is_not_judged_against_a_turn_end_outside_the_window(tmp_path: Path) -> None:
    case = _stale_turn_end_file(tmp_path, "queued", 0, enqueue(900, "t1", "c1"))
    got, legacy = case.fold(tail=4096, wide=16384), case.legacy(tail=4096, wide=16384)
    assert legacy.verdict == FACTS_NO_RECORD and legacy.queued_reinvoke is False
    for name in ("queued_reinvoke", "queued_reinvoke_at"):
        assert getattr(got, name) == getattr(legacy, name), name


def test_pending_counts_from_a_turn_end_outside_the_window_are_not_carried_in(tmp_path: Path) -> None:
    case = _stale_turn_end_file(tmp_path, "pending", 3, {"type": "custom-title", "customTitle": "x", "timestamp": at(901)})
    got, legacy = case.fold(tail=4096, wide=16384), case.legacy(tail=4096, wide=16384)
    assert legacy.pending_background_agents is None and legacy.pending_workflows is None
    for name in ("pending_background_agents", "pending_workflows", "pending_field_present"):
        assert getattr(got, name) == getattr(legacy, name), name


def test_an_esc_inside_the_window_with_the_turn_end_beyond_it_carries_no_stale_counts(tmp_path: Path) -> None:
    records = [user(1, "go"), turn_end(2, pending=3)] + [pad(10 + i, i) for i in range(60)] + [user(900, "again"), esc(901)]
    case = build(tmp_path, "esc", records)
    got, legacy = case.fold(tail=4096, wide=16384), case.legacy(tail=4096, wide=16384)
    assert legacy.pending_background_agents is None and legacy.pending_workflows is None
    for name in ("pending_background_agents", "pending_workflows", "pending_field_present", "queued_reinvoke"):
        assert getattr(got, name) == getattr(legacy, name), name
