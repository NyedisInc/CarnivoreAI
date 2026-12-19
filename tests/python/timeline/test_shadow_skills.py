
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.core.attention.evidence import FAMILY_CLAUDE, FAMILY_CODEX
from src.core.skill_fires import tally as old_tally
from src.core.skill_fires.store import SkillFireStore
from src.core.timeline import index_read, shadow_common, shadow_skills as ss
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_REAL, gate_clean
from src.core.timeline.shadow_worker import ShadowWorker
from tests.python.timeline import shadow_t14e_support as support
from tests.python.timeline.shadow_t14e_support import CONV, assistant, reply, typed, user


def skill_call(second: int, call_id: str, name: str, **extra: Any) -> Dict[str, Any]:
    return {**assistant(second, [{"type": "tool_use", "id": call_id, "name": "Skill", "input": {"skill": name}}]), **extra}


def slash(second: int, name: str, **extra: Any) -> Dict[str, Any]:
    return user(second, f"<command-name>/{name}</command-name>", **extra)


def _records() -> List[Dict[str, Any]]:
    return [typed(0, "hi"), skill_call(1, "k1", "sme"), reply(2, msg="a"), typed(3, "again"), skill_call(4, "k2", "deploy"), slash(5, "release"), reply(6, msg="b")]


class Run:

    def __init__(self, tmp_path: Path, records: List[Dict[str, Any]], head: int = 0) -> None:
        self.state, self.parent = support.build(tmp_path, records, head=head)
        self.store = SkillFireStore(tmp_path / "skills" / "skill_fires.db")
        self.shadows = support.shadows(tmp_path)
        self.path = Path(str(self.parent.resolve()))
        self.size = ss.begin(self.path, shadows=self.shadows)
        self.cache = old_tally.SkillTallyCache(store=self.store, home=tmp_path)
        self.tally = self.cache.tally("claude", self.path)

    def compare(self, scan_state: str = "ok") -> Dict[str, Any]:
        worker = ShadowWorker()
        ss.submit(self.path, self.store, scan_state, self.size, state_dir=self.state, shadows=self.shadows, worker=worker)
        assert worker.drain()
        return self.shadows.snapshot()["days"][0]["consumers"][ss.CONSUMER]


def test_old_store_and_index_agree_on_the_fires(tmp_path: Path) -> None:
    run = Run(tmp_path, _records())
    assert run.tally.fired == 3
    day = run.compare()
    assert day["classes"] == {CLASS_AGREE: 1} and day["skips"] == {} and day["excluded"] == {} and gate_clean(day), day


def test_a_wrong_source_or_time_is_a_real_mismatch(tmp_path: Path) -> None:
    run = Run(tmp_path, _records())
    with sqlite3.connect(tmp_path / "skills" / "skill_fires.db") as conn:
        conn.execute("UPDATE skill_fires SET source = 'slash' WHERE skill = 'sme'")
        conn.execute("UPDATE skill_fires SET fired_at = '2020-01-01T00:00:00.000Z' WHERE skill = 'deploy'")
    day = run.compare()
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {"source": 1, "time": 1}, day


def test_a_builtin_command_is_excluded_not_compared(tmp_path: Path) -> None:
    records = _records()
    records[2:2] = [slash(2, "clear"), slash(2, "compact")]
    day = Run(tmp_path, records).compare()
    assert day["classes"] == {CLASS_AGREE: 1} and day["excluded"] == {ss.EXCLUDE_BUILTIN: 2}, day


def test_a_copied_head_counts(tmp_path: Path) -> None:
    day = Run(tmp_path, _records(), head=3).compare()
    assert day["classes"] == {CLASS_AGREE: 1}, day


def test_a_sidechain_skill_call_is_no_fire_on_either_side(tmp_path: Path) -> None:
    records = _records()
    records.insert(2, skill_call(2, "k9", "ghost", isSidechain=True))
    day = Run(tmp_path, records).compare()
    assert day["classes"] == {CLASS_AGREE: 1}, day


def test_a_fire_the_old_store_lacks_is_real(tmp_path: Path) -> None:
    run = Run(tmp_path, _records())
    with sqlite3.connect(tmp_path / "skills" / "skill_fires.db") as conn:
        conn.execute("DELETE FROM skill_fires WHERE skill = 'sme'")
    day = run.compare()
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {"present": 1}, day


def test_a_partial_or_unreadable_scan_is_a_skip(tmp_path: Path) -> None:
    run = Run(tmp_path, _records())
    worker = ShadowWorker()
    ss.submit(run.path, run.store, "partial", run.size, state_dir=run.state, shadows=run.shadows, worker=worker)
    ss.submit(run.path, run.store, "unreadable", run.size, state_dir=run.state, shadows=run.shadows, worker=worker)
    assert worker.drain()
    day = run.shadows.snapshot()["days"][0]["consumers"][ss.CONSUMER]
    assert day["skips"] == {ss.SKIP_PARTIAL: 1, ss.SKIP_UNMEASURED: 1} and day["comparisons"] == 0


def test_a_scan_that_ran_on_after_the_snapshot_is_not_a_mismatch(tmp_path: Path) -> None:
    run = Run(tmp_path, _records())
    with sqlite3.connect(tmp_path / "skills" / "skill_fires.db") as conn:
        conn.execute("INSERT INTO skill_fires VALUES (?, ?, 'late', 'claude', 'default', 'x', NULL, 'tool_use')", (str(run.path), run.size + 100))
    assert run.compare()["classes"] == {CLASS_AGREE: 1}


def test_a_row_limit_cut_is_a_skip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = Run(tmp_path, _records())
    monkeypatch.setattr(index_read, "MAX_CALL_ROWS", 2)
    day = run.compare()
    assert day["skips"] == {ss.SKIP_CAPPED: 1} and day["comparisons"] == 0


def test_not_indexed_behind_and_grown_files_are_skips(tmp_path: Path) -> None:
    run = Run(tmp_path, _records())
    with open(run.parent, "ab") as handle:
        handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
    ss.observe(run.path, run.store, run.size, state_dir=run.state, shadows=run.shadows)
    ss.observe(run.path, run.store, 10, state_dir=tmp_path / "no-index", shadows=run.shadows)
    ss.observe(run.path, run.store, run.size + 10_000, state_dir=run.state, shadows=run.shadows)
    day = run.shadows.snapshot()["days"][0]["consumers"][ss.CONSUMER]
    assert day["skips"] == {shadow_common.SKIP_MOVED: 1, shadow_common.SKIP_UNINDEXED: 1, shadow_common.SKIP_BEHIND: 1} and day["comparisons"] == 0


def test_a_shadow_that_raises_leaves_the_tally_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _records())
    plain = old_tally.SkillTallyCache(store=SkillFireStore(tmp_path / "a.db"), home=tmp_path).tally("claude", parent)

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("shadow bug")

    monkeypatch.setattr(ss, "begin", boom)
    monkeypatch.setattr(ss, "submit", boom)
    again = old_tally.SkillTallyCache(store=SkillFireStore(tmp_path / "b.db"), home=tmp_path).tally("claude", parent)
    assert again == plain and again.fired == 3


def test_the_hook_runs_end_to_end_for_claude_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _records())
    shadows, worker, begun = support.shadows(tmp_path), ShadowWorker(), []
    real_begin, real_submit = ss.begin, ss.submit
    monkeypatch.setattr(ss, "begin", lambda path: begun.append(path) or real_begin(path, shadows=shadows))
    monkeypatch.setattr(ss, "submit", lambda path, store, scan, size: real_submit(path, store, scan, size, state_dir=state, shadows=shadows, worker=worker))
    cache = old_tally.SkillTallyCache(store=SkillFireStore(tmp_path / "e.db"), home=tmp_path)
    assert cache.tally(FAMILY_CLAUDE, parent).fired == 3 and worker.drain()
    assert shadows.snapshot()["days"][0]["consumers"][ss.CONSUMER]["classes"] == {CLASS_AGREE: 1}
    begun.clear()
    cache.tally(FAMILY_CODEX, parent)
    assert begun == []


def test_the_snapshot_is_taken_before_the_old_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _records())
    shadows, worker = support.shadows(tmp_path), ShadowWorker()
    real_begin, real_submit, real_scan = ss.begin, ss.submit, old_tally.scan_file
    monkeypatch.setattr(ss, "begin", lambda path: real_begin(path, shadows=shadows))
    monkeypatch.setattr(ss, "submit", lambda path, store, scan, size: real_submit(path, store, scan, size, state_dir=state, shadows=shadows, worker=worker))

    def growing(*args: Any, **kwargs: Any) -> Any:
        with open(parent, "ab") as handle:
            handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
        return real_scan(*args, **kwargs)

    monkeypatch.setattr(old_tally, "scan_file", growing)
    old_tally.SkillTallyCache(store=SkillFireStore(tmp_path / "g.db"), home=tmp_path).tally("claude", parent)
    assert worker.drain()
    day = shadows.snapshot()["days"][0]["consumers"][ss.CONSUMER]
    assert day["skips"] == {shadow_common.SKIP_MOVED: 1} and day["comparisons"] == 0
