
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from src.core.attention.transcript_facts import FACTS_FOUND, parse_timestamp
from src.core.attention.transcript_facts import TranscriptFacts
from tests.python.timeline.fold_fixtures import NO_SKIP, WIDE, Case, assistant, at, build, differences, notice_text, quiet_pad, turn_end, user


def queue_op(second: int, operation: str, content: Optional[str] = None) -> Dict[str, Any]:
    record: Dict[str, Any] = {"type": "queue-operation", "operation": operation, "timestamp": at(second)}
    if content is not None:
        record["content"] = content
    return record


def _file(tmp_path: Path, name: str, tail: List[Dict[str, Any]]) -> Case:
    head = [user(1, "go"), assistant(5, [{"type": "text", "text": "done"}], stop="end_turn"), turn_end(10)]
    return build(tmp_path, name, head + tail)


READERS = ("legacy", "fold")


@pytest.fixture(params=READERS)
def reader(request: pytest.FixtureRequest) -> str:
    return request.param


def _facts(case: Case, reader: str) -> TranscriptFacts:
    facts = case.legacy(WIDE, WIDE) if reader == "legacy" else case.fold(WIDE, WIDE)
    assert facts.verdict == FACTS_FOUND
    return facts


OLD_COPY = notice_text("a1", "t_old")
NEW_COPY = notice_text("a1", "t_new")


def test_a_dequeued_notice_is_not_queued_in_either_reader(tmp_path: Path, reader: str) -> None:
    case = _file(tmp_path, "dequeued", [queue_op(20, "enqueue", OLD_COPY), queue_op(21, "dequeue")])
    facts = _facts(case, reader)
    assert facts.queued_reinvoke is False and facts.queued_reinvoke_at is None


def test_dequeue_takes_the_newest_entry_even_when_it_is_a_notice(tmp_path: Path, reader: str) -> None:
    case = _file(tmp_path, "newest", [queue_op(20, "enqueue", "next"), queue_op(21, "enqueue", OLD_COPY), queue_op(22, "dequeue")])
    facts = _facts(case, reader)
    assert facts.queued_reinvoke is False and facts.queued_reinvoke_at is None


def test_dequeue_takes_the_newest_prompt_and_leaves_an_older_notice(tmp_path: Path, reader: str) -> None:
    case = _file(tmp_path, "newest-prompt", [queue_op(20, "enqueue", OLD_COPY), queue_op(21, "enqueue", "next"), queue_op(22, "dequeue")])
    facts = _facts(case, reader)
    assert facts.queued_reinvoke is True and facts.queued_reinvoke_at == _stamp(20)


def test_remove_after_a_dequeued_old_copy_deletes_the_newer_copy(tmp_path: Path, reader: str) -> None:
    tail = [queue_op(20, "enqueue", OLD_COPY), queue_op(21, "dequeue"), turn_end(30),
            queue_op(40, "enqueue", OLD_COPY), queue_op(41, "remove", OLD_COPY)]
    facts = _facts(_file(tmp_path, "dequeued-then-removed", tail), reader)
    assert facts.queued_reinvoke is False and facts.queued_reinvoke_at is None


def test_two_notices_for_one_task_a_remove_names_the_newer_one(tmp_path: Path, reader: str) -> None:
    tail = [queue_op(20, "enqueue", OLD_COPY), queue_op(30, "enqueue", NEW_COPY), queue_op(31, "remove", NEW_COPY)]
    facts = _facts(_file(tmp_path, "names-newer", tail), reader)
    assert facts.queued_reinvoke is True and facts.queued_reinvoke_at == _stamp(20)


def test_two_notices_for_one_task_a_remove_names_the_older_one(tmp_path: Path, reader: str) -> None:
    tail = [queue_op(20, "enqueue", OLD_COPY), queue_op(30, "enqueue", NEW_COPY), queue_op(31, "remove", OLD_COPY)]
    facts = _facts(_file(tmp_path, "names-older", tail), reader)
    assert facts.queued_reinvoke is True and facts.queued_reinvoke_at == _stamp(30)


def test_a_remove_without_an_exact_copy_falls_back_to_the_newest_same_task_notice(tmp_path: Path, reader: str) -> None:
    other = notice_text("a1", "t_other")
    tail = [queue_op(20, "enqueue", OLD_COPY), queue_op(30, "enqueue", NEW_COPY), queue_op(31, "remove", other)]
    facts = _facts(_file(tmp_path, "id-fallback", tail), reader)
    assert facts.queued_reinvoke is True and facts.queued_reinvoke_at == _stamp(20)


def test_pop_all_empties_the_queue(tmp_path: Path, reader: str) -> None:
    case = _file(tmp_path, "popall", [queue_op(20, "enqueue", "next"), queue_op(21, "enqueue", OLD_COPY), queue_op(22, "popAll")])
    facts = _facts(case, reader)
    assert facts.queued_reinvoke is False


def _stamp(second: int) -> datetime:
    return parse_timestamp(at(second))


@pytest.mark.parametrize("operation", ["dequeue", "popAll"])
def test_an_operation_on_an_empty_queue_is_harmless(tmp_path: Path, reader: str, operation: str) -> None:
    facts = _facts(_file(tmp_path, "empty-" + operation, [queue_op(20, operation)]), reader)
    assert facts.queued_reinvoke is False


def test_the_two_readers_agree_on_a_mixed_queue(tmp_path: Path) -> None:
    tail = [queue_op(20, "enqueue", "next"), queue_op(21, "enqueue", OLD_COPY), queue_op(22, "dequeue"),
            queue_op(30, "enqueue", NEW_COPY), queue_op(31, "remove", OLD_COPY)]
    case = _file(tmp_path, "mixed", tail)
    assert differences(_facts(case, "fold"), _facts(case, "legacy"), NO_SKIP) == []


def test_a_notice_dequeued_at_once_is_not_charged_to_an_older_orphan(tmp_path: Path, reader: str) -> None:
    tail = [queue_op(20, "enqueue", OLD_COPY), queue_op(40, "enqueue", notice_text("b2", "t_b")), queue_op(40, "dequeue")]
    facts = _facts(_file(tmp_path, "orphan", tail), reader)
    assert facts.queued_reinvoke is True and facts.queued_reinvoke_at == _stamp(20)


def test_a_prompt_queued_before_the_window_does_not_split_the_readers(tmp_path: Path) -> None:
    padding = [quiet_pad(12 + index) for index in range(24)]
    tail = [queue_op(11, "enqueue", "next")] + padding + [turn_end(59), queue_op(60, "enqueue", OLD_COPY), queue_op(61, "dequeue")]
    case = _file(tmp_path, "pre-window-prompt", tail)
    window = 2048
    assert case.size > 4 * window and case.lines[3][2] < case.size - window
    fold, legacy = case.fold(window, window), case.legacy(window, window)
    assert fold.queued_reinvoke is False and legacy.queued_reinvoke is False
    assert fold.queued_reinvoke_at == legacy.queued_reinvoke_at


def test_a_remove_deletes_the_newest_same_text_copy_so_a_pre_window_copy_does_not_split_the_readers(tmp_path: Path) -> None:
    padding = [quiet_pad(12 + index) for index in range(24)]
    tail = [queue_op(11, "enqueue", OLD_COPY)] + padding + [turn_end(59), queue_op(60, "enqueue", OLD_COPY), queue_op(61, "remove", OLD_COPY)]
    case = _file(tmp_path, "pre-window-same-text", tail)
    window = 2048
    assert case.size > 4 * window and case.lines[3][2] < case.size - window
    fold, legacy = case.fold(window, window), case.legacy(window, window)
    assert legacy.queued_reinvoke is False
    assert fold.queued_reinvoke is False and fold.queued_reinvoke_at == legacy.queued_reinvoke_at
