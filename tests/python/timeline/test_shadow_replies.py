
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pytest

from src.core.swarm import reply_mirror as mirror, reply_turns
from src.core.timeline import index_read, shadow_common, shadow_replies as sr
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_EMPTY, CLASS_GAP, CLASS_KNOWN, CLASS_REAL, gate_clean
from src.core.timeline.shadow_spans import SpanReader
from src.core.timeline.shadow_worker import ShadowWorker
from tests.python.timeline import shadow_t14e_support as support
from tests.python.timeline.fold_fixtures import assistant, esc, turn_end
from tests.python.timeline.shadow_t14e_support import CONV, reply, typed

REF = "huddle:msg:9"
OWNER = f"please do the thing\n(owner_message_ref={REF})"
SECOND_REF = "huddle:msg:10"


def _matcher(ref: str = REF):
    return mirror.matcher(ref, datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc), {"owner_chat"}, "")


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][sr.CONSUMER]


def _run(tmp_path: Path, records: List[Dict[str, Any]], refs: Sequence[str] = (REF,), head: int = 0):
    state, parent = support.build(tmp_path, records, head=head)
    shadows = support.shadows(tmp_path)
    size = sr.begin(parent, shadows=shadows)
    matchers = [_matcher(ref) for ref in refs]
    turns = [reply_turns.find_turn(str(parent), "claude", matcher) for matcher in matchers]
    worker = ShadowWorker()
    sr.submit(parent, turns, [False] * len(turns), matchers, size, state_dir=state, shadows=shadows, worker=worker)
    assert worker.drain()
    return shadows, turns, state, parent


def _turn(*, final: bool = True, text: str = "the answer", ref_text: str = OWNER) -> List[Dict[str, Any]]:
    closing = [reply(1, text, msg="mA")] if final else [reply(1, text, msg="mA", stop=None), turn_end(2)]
    return [typed(0, ref_text), *closing]


def _agree(tmp_path: Path, records: List[Dict[str, Any]], refs: Sequence[str] = (REF,), head: int = 0):
    shadows, turns, _state, _parent = _run(tmp_path, records, refs, head)
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["skips"] == {} and day["excluded"] == {} and gate_clean(day), day
    return shadows, turns


def test_a_finished_turn_agrees_on_end_answer_and_length(tmp_path: Path) -> None:
    _shadows, turns = _agree(tmp_path, _turn())
    assert turns[0].complete and turns[0].key == "answer:mA" and turns[0].text == "the answer"


def test_a_wrong_answer_or_length_is_a_real_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _turn())
    shadows = support.shadows(tmp_path)
    old = [sr.OldTurn(True, True, "mZ", 3)]
    sr.observe(parent, old, [_matcher()], parent.stat().st_size, state_dir=state, shadows=shadows)
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {"answer": 1, "chars": 1}, day


def test_an_open_turn_agrees_and_an_interrupt_ends_with_no_answer(tmp_path: Path) -> None:
    running = [typed(0, OWNER), assistant(1, [{"type": "text", "text": "draft"}], msg="mA", stop="tool_use")]
    _shadows, turns = _agree(tmp_path / "open", running)
    assert not turns[0].complete
    _shadows, turns = _agree(tmp_path / "esc", [typed(0, OWNER), esc(1)])
    assert turns[0].complete and turns[0].text is None


def test_two_owner_messages_one_turn_share_its_answer(tmp_path: Path) -> None:
    queued = {"type": "attachment", "timestamp": "2026-11-01T10:00:01.500Z",
              "attachment": {"type": "queued_command", "prompt": f"and also this\n(owner_message_ref={SECOND_REF})"}}
    records = [typed(0, OWNER), queued, reply(2, "both done", msg="mA")]
    _shadows, turns = _agree(tmp_path, records, refs=(REF, SECOND_REF))
    assert turns[0].key == turns[1].key == "answer:mA"


def test_a_prompt_in_neither_transcript_compares_nothing(tmp_path: Path) -> None:
    shadows, turns, _state, _parent = _run(tmp_path, [typed(0, "no ref here"), reply(1)])
    assert turns == [None] and _day(shadows)["classes"] == {CLASS_EMPTY: 1}


def test_a_copied_head_counts(tmp_path: Path) -> None:
    records = _turn() + [typed(10, "own prompt"), reply(11, msg="mB")]
    _shadows, turns = _agree(tmp_path, records, head=2)
    assert turns[0].key == "answer:mA"


def test_a_stop_hook_end_makes_the_old_reader_cross_into_the_next_turn(tmp_path: Path) -> None:
    records = _turn(final=False, text="first answer") + [typed(10, "second prompt"), reply(11, "SECOND TEXT", msg="mB")]
    shadows, turns, _state, _parent = _run(tmp_path, records)
    assert turns[0].complete and turns[0].key == "answer:mB" and turns[0].text == "SECOND TEXT"
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and set(day["known"]) == {sr.BUG_CROSSED} and day["real_fields"] == {} and gate_clean(day), day


def test_an_old_answer_that_is_no_later_turns_reply_is_real(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _turn(final=False) + [typed(10, "next"), reply(11, msg="mB")])
    shadows = support.shadows(tmp_path)
    sr.observe(parent, [sr.OldTurn(True, True, "mQ", 5)], [_matcher()], parent.stat().st_size, state_dir=state, shadows=shadows)
    assert _day(shadows)["classes"] == {CLASS_REAL: 1}


def test_a_stop_hook_end_with_no_later_turn_leaves_the_old_turn_open(tmp_path: Path) -> None:
    shadows, turns, _state, _parent = _run(tmp_path, _turn(final=False))
    assert turns[0].complete is False
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and set(day["known"]) == {sr.BUG_UNSEEN} and gate_clean(day), day


def test_an_api_error_turn_is_a_timeline_gap_not_an_old_reader_bug(tmp_path: Path) -> None:
    error = assistant(1, [{"type": "text", "text": "API Error: 500"}], msg="mE", stop="stop_sequence", isApiErrorMessage=True, error="unknown")
    shadows, turns, _state, _parent = _run(tmp_path, [typed(0, OWNER), error, turn_end(2)])
    assert turns[0].text == "API Error: 500"
    day = _day(shadows)
    assert day["classes"] == {CLASS_GAP: 1} and day["gaps"] == {sr.GAP_API_ERROR: 2} and day["known"] == {} and not gate_clean(day), day


def test_a_reply_span_that_holds_no_such_message_is_real(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _turn())
    row = dict(index_read.prompt_turns(state, CONV, include_inherited=True)[0])
    row.update(reply_msg="nobody")
    with SpanReader(parent) as spans:
        assert sr.answer_chars(spans, row) == sr.NOT_THE_REPLY


def test_beyond_its_window_and_capped_searches_are_excluded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, _turn() + [typed(10, "later"), reply(11, msg="mB")])
    shadows = support.shadows(tmp_path)
    size = parent.stat().st_size
    monkeypatch.setattr(reply_turns, "WINDOWS", (10,))
    sr.observe(parent, [sr.OldTurn(False)], [_matcher()], size, state_dir=state, shadows=shadows)
    monkeypatch.undo()
    monkeypatch.setattr(sr, "MAX_CANDIDATES", 1)
    sr.observe(parent, [sr.OldTurn(False)], [_matcher()], size, state_dir=state, shadows=shadows)
    assert _day(shadows)["excluded"] == {sr.EXCLUDE_BEYOND_WINDOW: 1, sr.EXCLUDE_SEARCH_CAPPED: 1} and _day(shadows)["comparisons"] == 0


def test_an_unreadable_old_read_is_excluded(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _turn())
    shadows = support.shadows(tmp_path)
    sr.observe(parent, [sr.OldTurn(False, unreadable=True)], [_matcher()], parent.stat().st_size, state_dir=state, shadows=shadows)
    assert _day(shadows)["excluded"] == {shadow_common.EXCLUDE_UNREADABLE: 1}


def test_not_indexed_behind_and_grown_files_are_skips(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, _turn())
    shadows = support.shadows(tmp_path)
    size = sr.begin(parent, shadows=shadows) or 0
    with open(parent, "ab") as handle:
        handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
    olds, matchers = [sr.OldTurn(False)], [_matcher()]
    sr.observe(parent, olds, matchers, size, state_dir=state, shadows=shadows)
    sr.observe(parent, olds, matchers, 10, state_dir=tmp_path / "no-index", shadows=shadows)
    sr.observe(parent, olds, matchers, size + 10_000, state_dir=state, shadows=shadows)
    assert _day(shadows)["skips"] == {shadow_common.SKIP_MOVED: 1, shadow_common.SKIP_UNINDEXED: 1, shadow_common.SKIP_BEHIND: 1}


def _hooked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, family: str = "claude"):
    state, parent = support.build(tmp_path, _turn())
    monkeypatch.setattr(mirror, "_locate", lambda conn, agent: (str(parent), family))
    monkeypatch.setattr(mirror, "_state_dir", lambda: tmp_path)
    shadows, worker, begun = support.shadows(tmp_path), ShadowWorker(), []
    real_begin, real_submit = sr.begin, sr.submit
    monkeypatch.setattr(sr, "begin", lambda path: begun.append(path) or real_begin(path, shadows=shadows))
    monkeypatch.setattr(sr, "submit", lambda path, turns, broken, matchers, size: real_submit(
        path, turns, broken, matchers, size, state_dir=state, shadows=shadows, worker=worker))
    refs = [(REF, datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc), {"owner_chat"})]
    return (lambda: mirror._turns(None, {"id": 1}, refs)), begun, shadows, worker


def test_the_hook_runs_end_to_end_for_claude_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    call, begun, shadows, worker = _hooked(tmp_path / "claude", monkeypatch)
    assert call()[0].key == "answer:mA" and worker.drain()
    assert _day(shadows)["classes"] == {CLASS_AGREE: 1} and len(begun) == 1
    codex_call, codex_begun, _s, _w = _hooked(tmp_path / "codex", monkeypatch, family="codex")
    monkeypatch.setattr(reply_turns, "find_turn", lambda *a, **k: None)
    assert codex_call() == [None] and codex_begun == []


def test_a_shadow_that_raises_leaves_the_turns_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    call, _begun, _shadows, _worker = _hooked(tmp_path, monkeypatch)
    plain = call()

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("shadow bug")

    monkeypatch.setattr(sr, "begin", boom)
    monkeypatch.setattr(sr, "submit", boom)
    assert call() == plain and plain[0] is not None


def test_an_unreadable_transcript_is_flagged_for_the_shadow_and_answers_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    call, _begun, _shadows, _worker = _hooked(tmp_path, monkeypatch)
    seen: List[Optional[Sequence[bool]]] = []
    monkeypatch.setattr(sr, "submit", lambda path, turns, broken, matchers, size: seen.append(list(broken)))

    def unreadable(*_a: Any, **_k: Any) -> None:
        raise OSError("gone")

    monkeypatch.setattr(reply_turns, "find_turn", unreadable)
    assert call() == [None] and seen == [[True]]


def test_the_snapshot_is_taken_before_the_old_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    call, _begun, shadows, worker = _hooked(tmp_path, monkeypatch)
    real_find = reply_turns.find_turn

    def growing(path: str, family: str, matches: Any) -> Any:
        with open(path, "ab") as handle:
            handle.write(b'{"type":"system","timestamp":"2026-11-01T10:00:09.000Z"}\n')
        return real_find(path, family, matches)

    monkeypatch.setattr(reply_turns, "find_turn", growing)
    assert call()[0] is not None and worker.drain()
    assert _day(shadows)["skips"] == {shadow_common.SKIP_MOVED: 1} and _day(shadows)["comparisons"] == 0


def test_an_interrupted_turn_has_no_answer_even_after_replies(tmp_path: Path) -> None:
    records = [typed(0, OWNER), assistant(1, [{"type": "text", "text": "partial"}], msg="mA", stop="tool_use"), esc(2)]
    _shadows, turns = _agree(tmp_path, records)
    assert turns[0].complete and turns[0].text is None


def test_a_turn_that_wrote_no_end_makes_the_old_reader_cross_into_a_later_turn(tmp_path: Path) -> None:
    records = [typed(0, OWNER), assistant(1, [{"type": "text", "text": "working"}], msg="mA", stop="tool_use"), typed(10, "later"), reply(11, "LATER", msg="mB")]
    shadows, turns, _state, _parent = _run(tmp_path, records)
    assert turns[0].key == "answer:mB"
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and set(day["known"]) == {sr.BUG_CROSSED}, day


def test_a_text_less_end_record_inside_the_turn_loses_the_real_answer(tmp_path: Path) -> None:
    records = [typed(0, OWNER), assistant(1, [{"type": "thinking", "thinking": "hm"}], msg="mA", stop="end_turn"), reply(2, "the real answer", msg="mB"), turn_end(3)]
    shadows, turns, _state, _parent = _run(tmp_path, records)
    assert turns[0].key == "answer:mA" and turns[0].text is None
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and set(day["known"]) == {sr.BUG_TEXT_LESS} and gate_clean(day), day


def test_an_api_error_after_replies_is_still_the_gap(tmp_path: Path) -> None:
    error = assistant(3, [{"type": "text", "text": "API Error: 529"}], msg="mE", stop="stop_sequence", isApiErrorMessage=True, error="unknown")
    records = [typed(0, OWNER), assistant(1, [{"type": "text", "text": "partial"}], msg="mA", stop="tool_use"), error, turn_end(4)]
    shadows, turns, _state, _parent = _run(tmp_path, records)
    assert turns[0].key == "answer:mE"
    assert _day(shadows)["classes"] == {CLASS_GAP: 1}, _day(shadows)


def test_a_no_end_turn_crossed_into_a_later_interrupt_is_known(tmp_path: Path) -> None:
    records = [typed(0, OWNER), assistant(1, [{"type": "text", "text": "working"}], msg="mA", stop="tool_use"), typed(10, "later"), esc(11)]
    shadows, turns, _state, _parent = _run(tmp_path, records)
    assert turns[0].complete and turns[0].text is None
    assert _day(shadows)["classes"] == {CLASS_KNOWN: 1}, _day(shadows)


def test_a_text_less_old_answer_outside_the_turn_is_real(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, [typed(0, OWNER), reply(1, "the real answer", msg="mB"), turn_end(2)])
    shadows = support.shadows(tmp_path)
    sr.observe(parent, [sr.OldTurn(True, True, "mZ", 0)], [_matcher()], parent.stat().st_size, state_dir=state, shadows=shadows)
    assert _day(shadows)["classes"] == {CLASS_REAL: 1}


def test_a_turn_a_task_notice_opened_is_still_a_later_turn(tmp_path: Path) -> None:
    notice = user_notice(5)
    records = _turn(final=False) + [notice, reply(6, "NOTICE ANSWER", msg="mN"), turn_end(7)]
    shadows, turns, _state, _parent = _run(tmp_path, records)
    assert turns[0].key == "answer:mN"
    assert _day(shadows)["classes"] == {CLASS_KNOWN: 1}, _day(shadows)


def user_notice(second: int) -> Dict[str, Any]:
    text = "<task-notification><task-id>t1</task-id><status>completed</status></task-notification>"
    return support.user(second, text, origin={"kind": "task-notification"})
