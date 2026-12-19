
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.core.session_conversations import prompt_texts as old_reader
from src.core.timeline import index_read, shadow_common, shadow_prompts as sp, shadow_spans
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_KNOWN, CLASS_REAL, gate_clean
from src.core.timeline.shadow_worker import ShadowWorker
from tests.python.timeline import shadow_t14e_support as support
from tests.python.timeline.shadow_t14e_support import CONV, assistant, conversation, typed, user

NOTICE = "<task-notification><task-id>t1</task-id><status>completed</status></task-notification>"


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][sp.CONSUMER]


def _shadow_once(tmp_path: Path, records: List[Dict[str, Any]], head: int = 0, scanned_from: int = 0):
    state, parent = support.build(tmp_path, records, head=head)
    shadows = support.shadows(tmp_path)
    size = sp.begin(parent, shadows=shadows)
    texts = old_reader.read_prompt_texts(CONV, None, corpus_root=tmp_path / "projects")
    worker = ShadowWorker()
    sp.submit(parent, texts, scanned_from, size, state_dir=state, shadows=shadows, worker=worker)
    assert worker.drain()
    return shadows, texts


def test_old_and_timeline_agree_on_the_typed_prompts(tmp_path: Path) -> None:
    shadows, texts = _shadow_once(tmp_path, conversation("alpha one", "beta", "gamma three"))
    assert texts == ["alpha one", "beta", "gamma three"]
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["skips"] == {} and day["excluded"] == {} and gate_clean(day), day


def test_the_order_is_compared(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, conversation("a", "bbbb", "cc"))
    shadows = support.shadows(tmp_path)
    old = sp.old_items(["a", "bbbb", "cc"])
    rows = index_read.prompts(state, CONV, typed=True, include_inherited=True)
    with shadow_spans.SpanReader(parent) as spans:
        new, _blank = sp.timeline_lengths(rows, spans, 0)
    assert new == [1, 4, 2]
    sp.compare(shadows, CONV, old, list(reversed(new)), False)
    assert _day(shadows)["classes"] == {CLASS_REAL: 1}


def test_a_copied_head_counts(tmp_path: Path) -> None:
    shadows, texts = _shadow_once(tmp_path, conversation("head one", "head two", "own three"), head=4)
    assert len(texts) == 3
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1}, day


def test_a_text_less_prompt_is_excluded_not_compared(tmp_path: Path) -> None:
    records = conversation("alpha")
    records[2:2] = [typed(5, [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}]), assistant(
        6, [{"type": "text", "text": "seen"}], msg="mi", stop="end_turn")]
    shadows, texts = _shadow_once(tmp_path, records)
    assert texts == ["alpha"]
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["excluded"] == {sp.EXCLUDE_NO_TEXT: 1}, day


def test_timeline_prompts_older_than_a_capped_old_list_are_excluded() -> None:
    old = sp.old_items(["a" * 3, "b" * 4])
    new = [9, 8, 3, 4]
    old_answer, new_answer, _classes, beyond, _gaps = sp.align(old, new, capped=True)
    assert beyond == 2 and old_answer == new_answer
    assert sp.align(old, new, capped=False)[3] == 0 and sp.align(old, new, capped=False)[0] != sp.align(old, new, capped=False)[1]


def test_prompts_before_the_old_tail_window_are_not_compared(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, conversation("first", "second", "third"))
    rows = index_read.prompts(state, CONV, typed=True, include_inherited=True)
    newest_two = min(row["start_off"] for row in rows[:2])
    with shadow_spans.SpanReader(parent) as spans:
        assert sp.timeline_lengths(rows, spans, newest_two)[0] == [6, 5]


def test_a_pre_2_1_111_task_notice_is_a_known_old_reader_bug(tmp_path: Path) -> None:
    records = conversation("alpha")
    records.insert(2, user(5, NOTICE, version="2.0.5"))
    shadows, texts = _shadow_once(tmp_path, records)
    assert NOTICE in texts
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {sp.BUG_TASK_NOTICE: 1} and gate_clean(day), day
    recent = conversation("alpha")
    recent.insert(2, user(5, NOTICE, version="2.1.200", origin={"kind": "task-notification"}))
    other, other_texts = _shadow_once(tmp_path / "recent", recent)
    assert NOTICE not in other_texts and _day(other)["classes"] == {CLASS_AGREE: 1}


def test_a_command_record_with_list_content_is_a_known_old_reader_bug(tmp_path: Path) -> None:
    records = conversation("alpha")
    records[2:2] = [user(5, [{"type": "text", "text": "<command-name>/foo</command-name>"}]),
                    user(6, [{"type": "text", "text": "<local-command-stdout>out</local-command-stdout>"}]),
                    user(7, "<command-name>/bar</command-name>")]
    shadows, texts = _shadow_once(tmp_path, records)
    assert len(texts) == 3 and "<command-name>/bar</command-name>" not in texts
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {sp.BUG_COMMAND: 2} and gate_clean(day), day


def test_an_old_only_prompt_of_no_declared_class_is_real(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    sp.compare(shadows, CONV, sp.old_items(["alpha", "mystery"]), [5], False)
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day["known"] == {} and day["real_fields"] == {"present": 1}


def test_a_row_whose_span_is_not_a_typed_prompt_is_real(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, conversation("alpha"))
    rows = [dict(row) for row in index_read.prompts(state, CONV, typed=True, include_inherited=True)]
    reply_end = parent.read_bytes().splitlines(keepends=True)
    start = len(reply_end[0])
    rows[0].update(start_off=start, off=start + len(reply_end[1]))
    with shadow_spans.SpanReader(parent) as spans:
        assert sp.timeline_lengths(rows, spans, 0)[0] == [sp.NOT_A_PROMPT]
    shadows = support.shadows(tmp_path)
    sp.compare(shadows, CONV, sp.old_items(["alpha"]), [sp.NOT_A_PROMPT], False)
    assert _day(shadows)["classes"] == {CLASS_REAL: 1}


def test_not_indexed_behind_and_grown_files_are_skips(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, conversation("alpha"))
    shadows = support.shadows(tmp_path)
    size = sp.begin(parent, shadows=shadows)
    with open(parent, "ab") as handle:
        handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
    sp.observe(parent, sp.old_items(["alpha"]), 0, size or 0, False, state_dir=state, shadows=shadows)
    assert _day(shadows)["skips"] == {shadow_common.SKIP_MOVED: 1}
    sp.observe(parent, [], 0, 10, False, state_dir=tmp_path / "no-index", shadows=shadows)
    assert _day(shadows)["skips"][shadow_common.SKIP_UNINDEXED] == 1
    sp.observe(parent, [], 0, (size or 0) + 10_000, False, state_dir=state, shadows=shadows)
    assert _day(shadows)["skips"][shadow_common.SKIP_BEHIND] == 1
    assert _day(shadows)["comparisons"] == 0


def test_span_problems_are_skips_never_mismatches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, conversation("alpha"))
    shadows = support.shadows(tmp_path)
    size = parent.stat().st_size
    monkeypatch.setattr(shadow_spans, "MAX_SPAN_BYTES", 8)
    sp.observe(parent, sp.old_items(["alpha"]), 0, size, False, state_dir=state, shadows=shadows)
    assert _day(shadows)["skips"] == {sp.SKIP_SPAN_CAP: 1}
    monkeypatch.undo()
    monkeypatch.setattr(index_read, "prompts", lambda *a, **k: [{"start_off": 3, "off": 9, "side": False}])
    sp.observe(parent, sp.old_items(["alpha"]), 0, size, False, state_dir=state, shadows=shadows)
    assert _day(shadows)["skips"][sp.SKIP_SPAN] == 1 and _day(shadows)["comparisons"] == 0


def test_a_shadow_that_raises_leaves_the_old_answer_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, conversation("alpha", "beta"))
    root = tmp_path / "projects"
    plain = old_reader.read_prompt_texts(CONV, None, corpus_root=root)

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("shadow bug")

    for name in ("begin", "submit", "unreadable"):
        monkeypatch.setattr(sp, name, boom)
    assert old_reader.read_prompt_texts(CONV, None, corpus_root=root) == plain == ["alpha", "beta"]
    from src.core.claude_title_sync import TAIL_READ_UNREADABLE, TranscriptTailRead

    monkeypatch.setattr(old_reader, "read_tail_records", lambda *a, **k: TranscriptTailRead(TAIL_READ_UNREADABLE, detail="x"))
    assert old_reader.read_prompt_texts(CONV, None, corpus_root=root) == []


def test_the_hook_runs_end_to_end_and_off_costs_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, conversation("alpha", "beta"))
    shadows, worker = support.shadows(tmp_path), ShadowWorker()
    real_begin, real_submit = sp.begin, sp.submit
    monkeypatch.setattr(sp, "begin", lambda path: real_begin(path, shadows=shadows))
    monkeypatch.setattr(sp, "submit", lambda path, texts, scanned, size: real_submit(
        path, texts, scanned, size, state_dir=state, shadows=shadows, worker=worker))
    old_reader.read_prompt_texts(CONV, None, corpus_root=tmp_path / "projects")
    assert worker.drain() and _day(shadows)["classes"] == {CLASS_AGREE: 1}
    assert real_begin(parent, shadows=support.shadows(tmp_path / "off", enabled=False)) is None


def test_the_snapshot_is_taken_before_the_old_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, conversation("alpha", "beta"))
    shadows, worker = support.shadows(tmp_path), ShadowWorker()
    real_begin, real_submit, real_tail = sp.begin, sp.submit, old_reader.read_tail_records
    monkeypatch.setattr(sp, "begin", lambda path: real_begin(path, shadows=shadows))
    monkeypatch.setattr(sp, "submit", lambda path, texts, scanned, size: real_submit(
        path, texts, scanned, size, state_dir=state, shadows=shadows, worker=worker))

    def growing(*args: Any, **kwargs: Any) -> Any:
        with open(parent, "ab") as handle:
            handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
        return real_tail(*args, **kwargs)

    monkeypatch.setattr(old_reader, "read_tail_records", growing)
    old_reader.read_prompt_texts(CONV, None, corpus_root=tmp_path / "projects")
    assert worker.drain() and _day(shadows)["skips"] == {shadow_common.SKIP_MOVED: 1} and _day(shadows)["comparisons"] == 0
