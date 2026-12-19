
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from src.core.timeline import reader_shadow as rs
from src.core.timeline.reader_shadow import KnownBugs, ReaderShadows

KNOWN = KnownBugs(names={"bug": "an old-reader bug"}, gaps={"gap": "a thing the timeline cannot say yet"})


def _shadows(tmp_path: Path, enabled: Any = lambda: True) -> ReaderShadows:
    return ReaderShadows(enabled=enabled, store_path=lambda: tmp_path / "s.json", every=0.0)


def _explain(diff: rs.Diff) -> Any:
    return {"end": "bug", "size": "gap", "other": "made_up"}.get(diff.field)


def _day(shadows: ReaderShadows) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"]["c"]


def test_a_declared_gap_is_its_own_class_outside_known(tmp_path: Path) -> None:
    shadows = _shadows(tmp_path)
    old = {"a": {"size": 1, "end": "o"}}
    assert shadows.observe("c", "s", {"a": {"size": 1}}, {"a": {"size": 2}}, KNOWN, _explain).klass == rs.CLASS_GAP
    assert shadows.observe("c", "s", old, {"a": {"size": 2, "end": "d"}}, KNOWN, _explain).klass == rs.CLASS_GAP
    assert shadows.observe("c", "s", {"a": {"other": 1, "size": 1}}, {"a": {"other": 2, "size": 2}}, KNOWN, _explain).klass == rs.CLASS_REAL
    assert shadows.observe("c", "s", {"a": {"end": 1}}, {"a": {"end": 2}}, KNOWN, _explain).klass == rs.CLASS_KNOWN
    day = _day(shadows)
    assert day["gaps"] == {"gap": 2 + 1} and day["known"] == {"bug": 2}, day
    assert day["real_fields"] == {"other": 1}
    assert not rs.gate_clean(day)


def test_an_empty_pair_is_its_own_class_and_never_agreement(tmp_path: Path) -> None:
    shadows = _shadows(tmp_path)
    shadows.observe("c", "s", {}, {}, KNOWN)
    day = _day(shadows)
    assert day["classes"] == {rs.CLASS_EMPTY: 1} and (day["comparisons"], day["empty"]) == (0, 1)


def test_the_gate_needs_comparisons_and_counts_gaps_and_real_against_it() -> None:
    assert not rs.gate_clean({"comparisons": 0, "classes": {}, "skips": {"index_behind": 9}})
    assert not rs.gate_clean({"comparisons": 0, "classes": {rs.CLASS_EMPTY: 5}})
    assert rs.gate_clean({"comparisons": 3, "classes": {rs.CLASS_AGREE: 2, rs.CLASS_KNOWN: 1}})
    assert not rs.gate_clean({"comparisons": 3, "classes": {rs.CLASS_AGREE: 2, rs.CLASS_GAP: 1}})
    assert not rs.gate_clean({"comparisons": 3, "classes": {rs.CLASS_AGREE: 2, rs.CLASS_REAL: 1}})


def test_excluded_rows_are_counted_by_reason_and_survive_a_restart(tmp_path: Path) -> None:
    shadows = ReaderShadows(enabled=lambda: True, store_path=lambda: tmp_path / "s.json", every=0.0, monotonic=iter(range(0, 10**6, 100)).__next__)
    shadows.exclude("c", "workflow_agent", 2)
    shadows.exclude("c", "unreadable:silent")
    shadows.exclude("c", "none", 0)
    shadows.observe("c", "s", {"a": {"size": 1}}, {"a": {"size": 2}}, KNOWN, _explain)
    assert _day(shadows)["excluded"] == {"workflow_agent": 2, "unreadable:silent": 1}
    store = tmp_path / "s.json"
    stored = json.loads(store.read_text())
    day = next(iter(stored["days"].values()))["c"]
    del day["gaps"], day["excluded"]
    store.write_text(json.dumps(stored))
    assert _day(_shadows(tmp_path))["classes"] == {rs.CLASS_GAP: 1}


def test_snapshot_reads_the_gate_before_it_takes_the_lock(tmp_path: Path) -> None:
    holder: Dict[str, ReaderShadows] = {}
    shadows = _shadows(tmp_path, enabled=lambda: not holder["s"]._lock.locked())
    holder["s"] = shadows
    assert shadows.snapshot()["enabled"] is True
