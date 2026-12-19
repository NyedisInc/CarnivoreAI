
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from src.core.session_token_usage.reader import SessionSubject
from src.core.timeline import index_read, shadow_timers as tm
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_REAL, gate_clean
from src.core.timers import session as timers_session
from src.core.timers.index import TimerIndex, read_timer_index
from src.core.timers.reader import PROCESS_GONE, ProcessFact
from tests.python.timeline import shadow_t14c_support as support
from tests.python.timeline.fold_fixtures import assistant, user
from tests.python.timeline.shadow_t14c_support import CONV

GONE = ProcessFact(PROCESS_GONE)
WAKEUP, CRON, DELETE = "ScheduleWakeup", "CronCreate", "CronDelete"


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][tm.CONSUMER]


def _old_index(parent: Path) -> TimerIndex:
    from src.core.session_token_usage.cache import IncrementalCache

    index = read_timer_index(parent, cache=IncrementalCache())
    assert index is not None
    return index


def _shadow_once(tmp_path: Path, records: List[Dict[str, Any]]):
    state, parent = support.build(tmp_path, records)
    shadows = support.shadows(tmp_path)
    size = tm.begin(CONV, parent, shadows=shadows)
    index = _old_index(parent)
    stats, sleeps = tm.old_stats(index)
    tm.observe(CONV, parent, stats, sleeps, size, state_dir=state, shadows=shadows)
    return shadows, state, parent, index


def _stat(calls: int, answered: int, failed: int = 0) -> Dict[str, int]:
    return {"calls": calls, "answered": answered, "failed": failed}


def test_old_and_timeline_agree_on_calls_answers_and_failures_and_the_sleep_shell_is_excluded(tmp_path: Path) -> None:
    shadows, state, _parent, index = _shadow_once(tmp_path, support.timers_records(wakeups=2))
    assert tm.old_stats(index) == ({WAKEUP: _stat(2, 2), CRON: _stat(1, 1), DELETE: _stat(1, 1)}, 1)
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["comparisons"] == 1 and day["excluded"] == {tm.EXCLUDE_SLEEP: 1} and gate_clean(day)
    assert tm.timeline_stats(index_read.timer_calls(state, CONV)) == {WAKEUP: _stat(2, 2), CRON: _stat(1, 1), DELETE: _stat(1, 1)}


def test_a_refused_call_is_failed_on_both_sides(tmp_path: Path) -> None:
    records = support.timers_records(wakeups=1)
    records[2] = support.refused(11, "w0")
    shadows, _state, _parent, index = _shadow_once(tmp_path, records)
    assert tm.old_stats(index)[0][WAKEUP] == _stat(1, 1, 1)
    assert _day(shadows)["classes"] == {CLASS_AGREE: 1}


def test_an_unanswered_call_is_not_counted_answered(tmp_path: Path) -> None:
    records = support.timers_records(wakeups=1)
    del records[2]
    shadows, _state, _parent, index = _shadow_once(tmp_path, records)
    assert tm.old_stats(index)[0][WAKEUP] == _stat(1, 0)
    assert _day(shadows)["classes"] == {CLASS_AGREE: 1}


def test_a_sidechain_timer_call_is_not_the_main_chains(tmp_path: Path) -> None:
    records = support.timers_records(wakeups=1)
    records.insert(3, {**support.tool_call(12, "ws", WAKEUP, delaySeconds=5, prompt="x"), "isSidechain": True})
    shadows, _state, _parent, index = _shadow_once(tmp_path, records)
    assert tm.old_stats(index)[0][WAKEUP] == _stat(1, 1)
    assert _day(shadows)["classes"] == {CLASS_AGREE: 1}


def test_a_dropped_tool_is_a_real_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.timers_records())
    stats, sleeps = tm.old_stats(_old_index(parent))
    rows = [row for row in index_read.timer_calls(state, CONV) if row["tool"] != DELETE]
    shadows = support.shadows(tmp_path)
    tm.compare(shadows, CONV, stats, sleeps, rows, wakeup_tool=WAKEUP, wakeup_cap=200)
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {"present": 1}
    assert shadows.snapshot()["samples"][0]["keys"] == [DELETE]


def test_a_differing_field_is_a_real_mismatch_on_that_field(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.timers_records(wakeups=1))
    stats, sleeps = tm.old_stats(_old_index(parent))
    rows = index_read.timer_calls(state, CONV)
    shadows = support.shadows(tmp_path)
    tm.compare(shadows, CONV, stats, sleeps, rows + [{"off": 1, "t": None, "tool": CRON, "tool_use_id": "x", "ok": None}], wakeup_tool=WAKEUP, wakeup_cap=200)
    answered = [dict(row, ok=None) if row["tool"] == DELETE else row for row in rows]
    tm.compare(shadows, CONV, stats, sleeps, answered, wakeup_tool=WAKEUP, wakeup_cap=200)
    failed = [dict(row, ok=False) if row["tool"] == WAKEUP else row for row in rows]
    tm.compare(shadows, CONV, stats, sleeps, failed, wakeup_tool=WAKEUP, wakeup_cap=200)
    assert _day(shadows)["real_fields"] == {tm.FIELD_CALLS: 1, tm.FIELD_ANSWERED: 1, tm.FIELD_FAILED: 1}


def test_a_trimmed_wakeup_entry_is_left_out_of_both_sides(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    rows = [{"off": n, "t": None, "tool": WAKEUP, "tool_use_id": f"w{n}", "ok": True} for n in range(9)]
    rows.append({"off": 99, "t": None, "tool": CRON, "tool_use_id": "c", "ok": True})
    tm.compare(shadows, CONV, {WAKEUP: _stat(3, 3), CRON: _stat(1, 1)}, 0, rows, wakeup_tool=WAKEUP, wakeup_cap=3)
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["excluded"] == {tm.EXCLUDE_TRIMMED: 1}


def test_a_cut_off_call_list_is_excluded_not_compared(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    rows = [{"off": n, "t": None, "tool": CRON, "tool_use_id": f"c{n}", "ok": True} for n in range(3)]
    tm.compare(shadows, CONV, {CRON: _stat(5, 5)}, 0, rows, wakeup_tool=WAKEUP, wakeup_cap=200, row_limit=3)
    day = _day(shadows)
    assert day["excluded"] == {tm.EXCLUDE_CAPPED: 1} and day["comparisons"] == 0


def test_the_old_tally_leaves_sleep_shells_to_the_excluded_counter(tmp_path: Path) -> None:
    _state, parent = support.build(tmp_path, support.timers_records())
    stats, sleeps = tm.old_stats(_old_index(parent))
    assert "Bash" not in stats and sleeps == 1
    assert tm.answer_of(stats) == {WAKEUP: _stat(2, 2), CRON: _stat(1, 1), DELETE: _stat(1, 1)}


def test_a_fired_wakeup_prompt_cannot_be_told_from_other_harness_text(tmp_path: Path) -> None:
    def shapes(root: Path, records: List[Dict[str, Any]]) -> List[Optional[str]]:
        state, _parent = support.build(root, records)
        return [row["shape"] for row in index_read.harness_prompts(state, CONV) or []]

    fired = support.timers_records(wakeups=1)
    fired.insert(4, user(20, "free text the harness injected", isMeta=True))
    plain = [user(0, "prompt", origin={"kind": "human"}, promptSource="typed"), user(5, "free text the harness injected", isMeta=True),
             assistant(9, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]
    assert shapes(tmp_path / "a", fired) == shapes(tmp_path / "b", plain) == ["other"]
    assert "last_turn_start" in tm.EXCLUDED_FIELDS


def test_no_difference_is_excused(tmp_path: Path) -> None:
    assert not tm.KNOWN.names and not tm.KNOWN.gaps


def test_the_excluded_fields_are_declared_with_their_reasons() -> None:
    assert {"input", "result", "last_turn_start", "status", "next_fire", "sleep_shell"} == set(tm.EXCLUDED_FIELDS)
    assert all(reason for reason in tm.EXCLUDED_FIELDS.values())


def test_not_indexed_behind_and_grown_files_are_skips_never_mismatches(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.timers_records())
    shadows = support.shadows(tmp_path)
    size = tm.begin(CONV, parent, shadows=shadows)
    calls = {"ScheduleWakeup": {"calls": 2, "answered": 2, "failed": 0}}
    tm.observe(CONV, parent, calls, 0, size, state_dir=tmp_path / "no-index", shadows=shadows)
    tm.observe(CONV, parent, calls, 0, size + 1, state_dir=state, shadows=shadows)
    with parent.open("ab") as handle:
        handle.write(b'{"type":"user"}\n')
    tm.observe(CONV, parent, calls, 0, size, state_dir=state, shadows=shadows)
    day = _day(shadows)
    assert day["skips"] == {tm.shadow_common.SKIP_UNINDEXED: 1, tm.shadow_common.SKIP_BEHIND: 1, tm.shadow_common.SKIP_MOVED: 1}
    assert day["classes"] == {}


def test_an_unreadable_old_index_is_counted_as_excluded(tmp_path: Path) -> None:
    _state, parent = support.build(tmp_path, support.timers_records())
    shadows = support.shadows(tmp_path)
    size = tm.begin(CONV, parent, shadows=shadows)
    parent.unlink()
    tm.submit(CONV, parent, None, size, shadows=shadows)
    assert _day(shadows)["excluded"] == {tm.shadow_common.EXCLUDE_UNREADABLE: 1}


def test_a_full_queue_is_a_counted_skip(tmp_path: Path) -> None:
    _state, parent = support.build(tmp_path, support.timers_records())
    shadows = support.shadows(tmp_path)

    class Full:
        def submit(self, _job: Any) -> bool:
            return False

    tm.submit(CONV, parent, _old_index(parent), tm.begin(CONV, parent, shadows=shadows), shadows=shadows, worker=Full())  # type: ignore[arg-type]
    assert _day(shadows)["skips"] == {tm.shadow_common.SKIP_QUEUE: 1}


def _subject(tmp_path: Path) -> SessionSubject:
    return SessionSubject("claude", CONV, str(tmp_path))


def test_the_session_read_takes_the_snapshot_before_the_index_read_and_submits_after_the_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    support.build(tmp_path, support.timers_records())
    steps: List[str] = []
    real_read = timers_session.read_timer_index
    monkeypatch.setattr(tm, "begin", lambda conv, path, **_k: steps.append("begin") or 1)
    monkeypatch.setattr(timers_session, "read_timer_index", lambda *a, **k: steps.append("read") or real_read(*a, **k))
    monkeypatch.setattr(tm, "submit", lambda conv, path, index, size, **_k: steps.append("submit"))
    answer = timers_session.read_session_timers(_subject(tmp_path), GONE, projects_dir=tmp_path / "projects")
    assert steps == ["begin", "read", "submit"] and answer.state == "ok" and answer.counts.total == 4


@pytest.mark.parametrize("hook", ["begin", "submit"])
def test_a_shadow_that_raises_leaves_the_old_answer_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hook: str) -> None:
    support.build(tmp_path, support.timers_records())
    plain = timers_session.read_session_timers(_subject(tmp_path), GONE, projects_dir=tmp_path / "projects",
                                               now=support.NOW_INSTANT).model_dump()

    def explode(*_a: Any, **_k: Any) -> Optional[int]:
        raise RuntimeError("shadow bug")

    monkeypatch.setattr(tm, "begin", explode if hook == "begin" else lambda *a, **k: 1)
    monkeypatch.setattr(tm, "submit", explode)
    hooked = timers_session.read_session_timers(_subject(tmp_path), GONE, projects_dir=tmp_path / "projects",
                                                now=support.NOW_INSTANT).model_dump()
    assert hooked == plain and hooked["state"] == "ok"
