
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List

import pytest

from src.core import test_write_guard
from src.core.crosstalk import native_mirror as old_reader
from src.core.swarm import reply_turns
from src.core.timeline import index_read, parity_days, reader_shadow, shadow_common, shadow_mirror as sm, shadow_prompts as sp, shadow_replies as sr
from src.core.timeline.reader_shadow import CLASS_GAP, CLASS_KNOWN, CLASS_REAL, SHADOWS, ReaderShadows
from src.core.timeline.shadow_worker import ShadowWorker
from tests.python.timeline import shadow_log_guard, shadow_t14e_support as support
from tests.python.timeline.fold_fixtures import assistant, turn_end
from tests.python.timeline.shadow_t14e_support import CONV, conversation, peer_message, reply, send_call, send_result, typed
from tests.python.timeline.test_shadow_replies import OWNER, _matcher, _turn

Patch = Callable[[Dict[str, Any]], Dict[str, Any]]


def _day(shadows: Any, consumer: str) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][consumer]


def _comparisons(shadows: Any, consumer: str) -> int:
    days = shadows.snapshot()["days"]
    return days[0]["consumers"].get(consumer, {}).get("comparisons", 0) if days else 0


def _replies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, records: List[Dict[str, Any]], patch: Patch) -> Dict[str, Any]:
    state, parent = support.build(tmp_path, records)
    shadows = support.shadows(tmp_path)
    size = sr.begin(parent, shadows=shadows)
    matchers = [_matcher()]
    turns = [reply_turns.find_turn(str(parent), "claude", matchers[0])]
    real = index_read.prompt_turns
    owner = min(row["turn"] for row in real(state, CONV, include_inherited=True))
    monkeypatch.setattr(index_read, "prompt_turns", lambda *a, **k: [patch(dict(row)) if row["turn"] == owner else row for row in real(*a, **k)])
    worker = ShadowWorker()
    sr.submit(parent, turns, [False], matchers, size, state_dir=state, shadows=shadows, worker=worker)
    assert worker.drain()
    return _day(shadows, sr.CONSUMER)


def _miss_end(row: Dict[str, Any]) -> Dict[str, Any]:
    row.update(ended_off=None, ended_at=None, end_via=None, end_kind=None, reply_final=False)
    return row


def _early_end(row: Dict[str, Any]) -> Dict[str, Any]:
    row.update(ended_off=row["turn_end_off"], end_via="duration", end_kind="done", reply_final=False)
    return row


def test_an_index_that_missed_the_end_is_real_not_a_crossing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    records = [typed(0, OWNER), reply(1, "right answer", msg="mA"), typed(10, "later"), reply(11, "LATER", msg="mB")]
    day = _replies(tmp_path, monkeypatch, records, _miss_end)
    assert day["classes"] == {CLASS_REAL: 1} and day["known"] == {}, day


def test_an_index_that_closed_a_running_turn_is_real_not_unseen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running = [typed(0, OWNER), assistant(1, [{"type": "text", "text": "working"}], msg="mA", stop="tool_use")]
    day = _replies(tmp_path, monkeypatch, running, _early_end)
    assert day["classes"] == {CLASS_REAL: 1} and day["known"] == {}, day


def test_a_phantom_later_turn_does_not_excuse_a_crossing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _turn(final=False))
    shadows = support.shadows(tmp_path)
    real = index_read.prompt_turns

    def phantom(*a: Any, **k: Any) -> List[Dict[str, Any]]:
        rows = real(*a, **k)
        return [*rows, {**rows[0], "turn": rows[0]["turn"] + 1, "turn_start": rows[0]["turn_end_off"], "reply_msg": "mZ", "off": rows[0]["off"] + 1}]

    monkeypatch.setattr(index_read, "prompt_turns", phantom)
    sr.observe(parent, [sr.OldTurn(True, True, "mZ", 5)], [_matcher()], parent.stat().st_size, state_dir=state, shadows=shadows)
    day = _day(shadows, sr.CONSUMER)
    assert day["classes"] == {CLASS_REAL: 1} and day["known"] == {}, day


def test_an_api_error_turn_is_a_gap_even_when_the_crossing_proof_holds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    records = _turn(final=False, text="first answer") + [typed(10, "second prompt"), reply(11, "SECOND TEXT", msg="mB")]
    day = _replies(tmp_path, monkeypatch, records, lambda row: {**row, "end_kind": "error"})
    assert day["classes"] == {CLASS_GAP: 1} and day["known"] == {}, day


def test_a_dropped_typed_prompt_that_starts_like_a_notice_is_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "<task-notification>pasted by a person</task-notification>"
    records = conversation("alpha")
    records.insert(2, typed(5, text))
    state, parent = support.build(tmp_path, records)
    shadows = support.shadows(tmp_path)
    real = index_read.prompts
    monkeypatch.setattr(index_read, "prompts", lambda *a, **k: [row for row in real(*a, **k) if row["chars"] != len(text)])
    items = sp.old_items(["alpha", text])
    sp.observe(parent, items, 0, parent.stat().st_size, False, state_dir=state, shadows=shadows)
    day = _day(shadows, sp.CONSUMER)
    assert day["classes"] == {CLASS_REAL: 1} and day["known"] == {}, day


def test_a_declared_prompt_class_with_no_line_in_its_gap_is_real(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    sp.compare(shadows, CONV, sp.old_items(["alpha", "<command-name>/x</command-name>"]), [5], False)
    day = _day(shadows, sp.CONSUMER)
    assert day["classes"] == {CLASS_REAL: 1} and day["known"] == {}, day


def test_a_command_line_in_the_gap_proves_the_class(tmp_path: Path) -> None:
    records = conversation("alpha", "beta")
    records.insert(2, support.user(5, [{"type": "text", "text": "<command-name>/foo</command-name>"}]))
    state, parent = support.build(tmp_path, records)
    shadows = support.shadows(tmp_path)
    sp.observe(parent, sp.old_items(["alpha", "<command-name>/foo</command-name>", "beta"]), 0, parent.stat().st_size, False, state_dir=state, shadows=shadows)
    assert _day(shadows, sp.CONSUMER)["known"] == {sp.BUG_COMMAND: 1}


def _hooked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shadows: ReaderShadows, state: Path, worker: ShadowWorker) -> None:
    real_begin, real_submit = sm.begin, sm.submit
    monkeypatch.setattr(sm, "begin", lambda path: real_begin(path, shadows=shadows))
    monkeypatch.setattr(sm, "submit", lambda path, events, lo, hi, size: real_submit(
        path, events, lo, hi, size, state_dir=state, shadows=shadows, worker=worker))


def test_a_pass_that_read_nothing_books_no_slot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    records = [typed(0, "hi"), send_call(1, "c1"), send_result(2, "c1"), peer_message(3), reply(4)]
    state, parent = support.build(tmp_path, records)
    full = parent.read_bytes()
    cut = len(full.splitlines(keepends=True)[0])
    parent.write_bytes(full[:cut])
    for held in (old_reader._positions, old_reader._pending, old_reader._unresolved, old_reader._refs, old_reader._committed):
        held.clear()
    key = str(parent)
    old_reader._positions[key] = cut
    old_reader._uncommitted.add(key)
    shadows = ReaderShadows(enabled=lambda: True, store_path=lambda: tmp_path / "shadows.json", monotonic=lambda: 100.0, every=60.0)
    worker = ShadowWorker()
    _hooked(tmp_path, monkeypatch, shadows, state, worker)
    old_reader._events(parent)
    parent.write_bytes(full)
    found, _snap = old_reader._events(parent)
    assert len(found) == 2 and worker.drain()
    old_reader._uncommitted.discard(key)
    assert _comparisons(shadows, sm.CONSUMER) == 1


def test_the_mirror_compares_no_more_than_once_a_minute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, [typed(0, "hi"), send_call(1, "c1"), send_result(2, "c1"), reply(3)])
    for held in (old_reader._positions, old_reader._pending, old_reader._unresolved, old_reader._refs, old_reader._committed):
        held.clear()
    shadows = ReaderShadows(enabled=lambda: True, store_path=lambda: tmp_path / "shadows.json", monotonic=lambda: 5.0, every=60.0)
    worker = ShadowWorker()
    _hooked(tmp_path, monkeypatch, shadows, state, worker)
    old_reader._events(parent)
    old_reader._positions[str(parent)] = 0
    old_reader._events(parent)
    assert worker.drain() and _day(shadows, sm.CONSUMER)["comparisons"] == 1


def test_the_parity_store_refuses_a_write_outside_the_temp_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    roots = tmp_path / "roots"
    roots.mkdir()
    monkeypatch.setattr(test_write_guard, "temp_roots", lambda: [roots.resolve()])
    fake_real = tmp_path / "fake-real-state" / "pipeline-plugins" / "timeline-reader-shadows.json"
    with pytest.raises(test_write_guard.OutsideTempWriteError):
        parity_days.DayStore(lambda: fake_real).write("{}")
    assert not fake_real.parent.exists()


def test_the_global_shadows_never_point_at_the_real_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CARNIVORE_STATE_DIR", str(tmp_path / "fake-real"))
    monkeypatch.setenv("CLOUDE_STATE_DIR", str(tmp_path / "fake-real"))
    assert SHADOWS._path_of() != reader_shadow.default_store_path()  # noqa: SLF001
    assert "fake-real" not in str(SHADOWS._path_of())  # noqa: SLF001
    monkeypatch.setattr(SHADOWS, "_enabled", lambda: True)
    SHADOWS.skip("isolation_probe", "probe")
    assert not (tmp_path / "fake-real").exists()


def test_both_state_dir_spellings_are_pinned() -> None:
    pinned = os.environ["CLOUDE_STATE_DIR"]
    assert Path(pinned).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()) and "Application Support" not in pinned
    assert "CARNIVORE_STATE_DIR" not in os.environ and "CLOUDECODE_STATE_DIR" not in os.environ


def test_an_exported_real_state_dir_cannot_win(tmp_path: Path) -> None:
    real = tmp_path / "Application Support" / "Carnivore"
    env = {**os.environ, "CARNIVORE_STATE_DIR": str(real), "CLOUDECODE_STATE_DIR": str(real), "CLOUDE_STATE_DIR": str(real)}
    me = f"{Path(__file__)}::test_both_state_dir_spellings_are_pinned"
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", me], env=env, cwd=Path(__file__).parents[3],
                          capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stdout[-1500:]
    assert not real.exists()


def _crossed_with_index_missing_the_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, miss: bool) -> Dict[str, Any]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    records = [typed(0, OWNER), assistant(1, [{"type": "text", "text": "partial"}], msg="mA", stop=None), turn_end(2), typed(10, "later"), reply(11, "LATER", msg="mB")]
    state, parent = support.build(tmp_path, records)
    shadows = support.shadows(tmp_path)
    size = sr.begin(parent, shadows=shadows)
    matcher = _matcher()
    turns = [reply_turns.find_turn(str(parent), "claude", matcher)]
    real_rows = index_read.prompt_turns
    first = min(row["turn"] for row in real_rows(state, parent.stem, include_inherited=True))

    def lossy(*args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
        rows = [dict(row) for row in real_rows(*args, **kwargs)]
        for row in rows:
            if miss and row["turn"] == first:
                row.update(ended_off=None, ended_at=None, end_via=None, end_kind=None, reply_final=False)
        return rows

    monkeypatch.setattr(index_read, "prompt_turns", lossy)
    worker = ShadowWorker()
    sr.submit(parent, turns, [False], [matcher], size, state_dir=state, shadows=shadows, worker=worker)
    assert worker.drain()
    return shadows.snapshot()["days"][0]["consumers"][sr.CONSUMER]


def test_an_index_that_missed_a_hook_end_the_file_shows_reads_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert set(_crossed_with_index_missing_the_end(tmp_path / "honest", monkeypatch, miss=False)["known"]) == {sr.BUG_CROSSED}
    day = _crossed_with_index_missing_the_end(tmp_path / "lossy", monkeypatch, miss=True)
    assert day["classes"] == {CLASS_REAL: 1} and day["known"] == {}, day


def test_a_shadow_job_that_hits_the_write_guard_fails_the_test(shadow_job_failures: List[Dict[str, Any]]) -> None:
    worker = ShadowWorker()

    def job() -> None:
        raise test_write_guard.OutsideTempWriteError("outside")

    assert worker.submit(job) and worker.drain()
    assert shadow_job_failures == [{"event": "timeline_reader_shadow_job_failed", "error": "OutsideTempWriteError"}]
    with pytest.raises(pytest.fail.Exception):
        shadow_log_guard.fail_on_guard_hits(shadow_job_failures)
    shadow_job_failures.clear()
