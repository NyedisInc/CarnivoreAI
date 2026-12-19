
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from src.core.crosstalk import native_mirror as old_reader
from src.core.timeline import index_read, shadow_common, shadow_mirror as sm
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_REAL, gate_clean
from src.core.timeline.shadow_worker import ShadowWorker
from tests.python.timeline import shadow_t14e_support as support
from tests.python.timeline.shadow_t14e_support import CONV, peer_message, reply, send_call, send_result, typed


@pytest.fixture(autouse=True)
def _fresh_old_reader() -> None:
    for held in (old_reader._positions, old_reader._pending, old_reader._unresolved, old_reader._refs, old_reader._committed):
        held.clear()
    old_reader._uncommitted.clear()


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][sm.CONSUMER]


def _pass(path: Path, state: Path, shadows: Any, size: int) -> Tuple[List[Any], int]:
    key = str(path)
    first = old_reader._positions.get(key, 0)
    found, _snap = old_reader._events(path)
    worker = ShadowWorker()
    sm.submit(path, sm.old_events(found, old_reader._refs.get(key, {})), first, old_reader._positions[key], size,
              state_dir=state, shadows=shadows, worker=worker)
    assert worker.drain()
    return found, old_reader._positions[key]


def _agree(tmp_path: Path, records: List[Dict[str, Any]], head: int = 0, klass: str = CLASS_AGREE) -> Tuple[Any, List[Any]]:
    state, parent = support.build(tmp_path, records, head=head)
    shadows = support.shadows(tmp_path)
    found, _end = _pass(parent, state, shadows, sm.begin(parent, shadows=shadows) or 0)
    day = _day(shadows)
    assert day["classes"] == {klass: 1} and day["skips"] == {} and (klass == "empty" or gate_clean(day)), day
    return shadows, found


def _records() -> List[Dict[str, Any]]:
    return [typed(0, "hi"), send_call(1, "c1"), send_result(2, "c1"), peer_message(3), reply(4)]


def test_outbound_and_inbound_agree(tmp_path: Path) -> None:
    shadows, found = _agree(tmp_path, _records())
    assert [event[1] for event in found] == ["outbound", "inbound"] and _day(shadows)["excluded"] == {}


def test_only_the_pass_range_is_compared(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _records())
    shadows = support.shadows(tmp_path)
    _pass(parent, state, shadows, sm.begin(parent, shadows=shadows) or 0)
    from tests.python.timeline.exposure_helpers import append, build_index

    append(parent, [send_call(6, "c2", body="more"), send_result(7, "c2", msg_id="native2"), reply(8, msg="m2")])
    second = tmp_path / "second-index"
    build_index(second, parent)
    again = support.shadows(tmp_path / "again")
    found, _end = _pass(parent, second, again, sm.begin(parent, shadows=again) or 0)
    assert [event[1] for event in found] == ["outbound"]
    assert _day(again)["classes"] == {CLASS_AGREE: 1}, _day(again)


def test_a_result_that_stated_no_success_is_not_a_mirrored_call(tmp_path: Path) -> None:
    records = [typed(0, "hi"), send_call(1, "c1"), send_result(2, "c1", success=False), send_call(3, "c2"), send_result(4, "c2", success=None), reply(5)]
    _shadows, found = _agree(tmp_path, records, klass="empty")
    assert found == []


def test_an_errored_result_the_old_reader_mirrors_is_a_real_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, [typed(0, "hi"), send_call(1, "c1"), send_result(2, "c1", is_error=True), reply(3)])
    shadows = support.shadows(tmp_path)
    found, _end = _pass(parent, state, shadows, sm.begin(parent, shadows=shadows) or 0)
    assert len(found) == 1
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {"ok": 1}, day


def test_a_sidechain_call_in_the_main_file_is_mirrored_by_both(tmp_path: Path) -> None:
    records = [typed(0, "hi"), send_call(1, "c1", isSidechain=True), send_result(2, "c1", isSidechain=True), reply(3)]
    _shadows, found = _agree(tmp_path, records)
    assert len(found) == 1


def test_a_crosstalk_from_body_is_excluded_not_a_mismatch(tmp_path: Path) -> None:
    records = [typed(0, "hi"), peer_message(1, msg_id="p1", body="crosstalk from @someone, hello"), peer_message(2, msg_id="p2"), reply(3)]
    shadows, found = _agree(tmp_path, records)
    assert [event[1] for event in found] == ["inbound"] and _day(shadows)["excluded"] == {sm.EXCLUDE_NOT_MIRRORED: 1}


def test_a_text_guessed_crosstalk_prompt_is_not_a_candidate(tmp_path: Path) -> None:
    envelope = "thread t-1 msg m-2 from a peer"
    shadows, found = _agree(tmp_path, [typed(0, "hi"), typed(1, envelope), reply(2)], klass="empty")
    assert found == [] and _day(shadows)["excluded"] == {}


def test_a_copied_head_counts(tmp_path: Path) -> None:
    records = [typed(0, "head"), send_call(1, "c1"), send_result(2, "c1"), typed(5, "own"), send_call(6, "c2"), send_result(7, "c2", msg_id="n2"), reply(8)]
    _shadows, found = _agree(tmp_path, records, head=3)
    assert [event[1] for event in found] == ["outbound", "outbound"]


def test_an_old_event_the_index_lacks_is_real(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _records())
    shadows = support.shadows(tmp_path)
    size = parent.stat().st_size
    lines = parent.read_bytes().splitlines(keepends=True)
    start = len(lines[0]) + len(lines[1]) + len(lines[2])
    worker = ShadowWorker()
    sm.submit(parent, [(sm.DIRECTION_OUT, start, len(lines[3]), len(lines[0]), len(lines[1]))], 0, size, size, state_dir=state, shadows=shadows, worker=worker)
    assert worker.drain()
    assert _day(shadows)["classes"] == {CLASS_REAL: 1}


def test_a_range_the_row_limit_cut_is_a_skip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _records() + [send_call(7, "c2"), send_result(8, "c2", msg_id="n2"), reply(9, msg="m9")])
    monkeypatch.setattr(index_read, "MAX_CALL_ROWS", 1)
    shadows = support.shadows(tmp_path)
    _pass(parent, state, shadows, sm.begin(parent, shadows=shadows) or 0)
    assert _day(shadows)["skips"] == {sm.SKIP_CAPPED: 1} and _day(shadows)["comparisons"] == 0


def test_not_indexed_behind_and_grown_files_are_skips(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _records())
    shadows = support.shadows(tmp_path)
    size = sm.begin(parent, shadows=shadows) or 0
    with open(parent, "ab") as handle:
        handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
    sm.observe(parent, [], 0, size, size, state_dir=state, shadows=shadows)
    sm.observe(parent, [], 0, 10, 10, state_dir=tmp_path / "no-index", shadows=shadows)
    sm.observe(parent, [], 0, size + 10_000, size + 10_000, state_dir=state, shadows=shadows)
    assert _day(shadows)["skips"] == {shadow_common.SKIP_MOVED: 1, shadow_common.SKIP_UNINDEXED: 1, shadow_common.SKIP_BEHIND: 1}
    assert _day(shadows)["comparisons"] == 0


def test_a_shadow_that_raises_leaves_the_pass_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _state, parent = support.build(tmp_path, _records())
    plain, _snap = old_reader._events(parent)
    old_reader._positions.clear()
    old_reader._refs.clear()
    old_reader._pending.clear()

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("shadow bug")

    monkeypatch.setattr(sm, "begin", boom)
    monkeypatch.setattr(sm, "submit", boom)
    found, snapshot = old_reader._events(parent)
    assert found == plain and snapshot is not None


def test_the_hook_runs_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _records())
    shadows, worker = support.shadows(tmp_path), ShadowWorker()
    real_begin, real_submit = sm.begin, sm.submit
    monkeypatch.setattr(sm, "begin", lambda path: real_begin(path, shadows=shadows))
    monkeypatch.setattr(sm, "submit", lambda path, events, lo, hi, size: real_submit(
        path, events, lo, hi, size, state_dir=state, shadows=shadows, worker=worker))
    found, _snap = old_reader._events(parent)
    assert len(found) == 2 and worker.drain()
    assert _day(shadows)["classes"] == {CLASS_AGREE: 1}


def test_the_snapshot_is_taken_before_the_old_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _records())
    shadows, worker = support.shadows(tmp_path), ShadowWorker()
    real_begin, real_submit, real_scan = sm.begin, sm.submit, old_reader._scan_line
    monkeypatch.setattr(sm, "begin", lambda path: real_begin(path, shadows=shadows))
    monkeypatch.setattr(sm, "submit", lambda path, events, lo, hi, size: real_submit(
        path, events, lo, hi, size, state_dir=state, shadows=shadows, worker=worker))
    grown = []

    def growing(*args: Any, **kwargs: Any) -> None:
        if not grown:
            grown.append(True)
            with open(parent, "ab") as handle:
                handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
        real_scan(*args, **kwargs)

    monkeypatch.setattr(old_reader, "_scan_line", growing)
    old_reader._events(parent)
    assert worker.drain() and _day(shadows)["skips"] == {shadow_common.SKIP_MOVED: 1} and _day(shadows)["comparisons"] == 0
