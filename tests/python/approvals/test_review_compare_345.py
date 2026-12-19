
from __future__ import annotations

import asyncio
import time
import time
from typing import Callable, List

import pytest

from src.core.approvals.answer import AnswerRefused, Choice, answer_dialog
from src.core.approvals.extract import extract_dialog
from tests.python.approvals.review_pane_341 import ReviewPane


def _run(pane: ReviewPane, choice: Choice) -> None:
    dialog = extract_dialog(pane.screen(), "claude")
    assert dialog is not None
    asyncio.run(answer_dialog(family="claude", fingerprint=dialog.fingerprint, choice=choice, capture=pane.capture, send=pane.send))


def _lines(*rest: str, first: str = "  Delete:    No") -> Callable[[List[str]], List[str]]:
    return lambda picked: [first, *rest]


def test_a_single_select_label_with_a_comma_is_compared_whole() -> None:
    pane = ReviewPane(["Delete", "Ship"], ["Yes, ship it today", "No"], False,
                      lambda picked: ["  Delete:    No", f"  Ship:      {picked[0]}"])
    _run(pane, Choice(option="Yes, ship it today"))
    assert pane.submitted


def test_a_single_select_answer_that_only_starts_like_the_review_line_is_refused() -> None:
    pane = ReviewPane(["Delete", "Ship"], ["Yes", "Yes, ship it today"], False,
                      lambda picked: ["  Delete:    No", "  Ship:      Yes, ship it today"], descriptions=["Do it.", "Do it today."])
    with pytest.raises(AnswerRefused) as refused:
        _run(pane, Choice(option="Yes"))
    assert refused.value.reason == "review_mismatch" and not pane.submitted


@pytest.mark.parametrize("shown", ["Build, test and tag, Push", "Push, Build, test and tag", '"Build, test and tag", Push'])
def test_a_multi_select_label_with_a_comma_is_one_item(shown: str) -> None:
    pane = ReviewPane(["Delete", "Steps"], ["Build, test and tag", "Push", "Deploy"], True,
                      lambda picked: ["  Delete:    No", f"  Steps:     {shown}"])
    _run(pane, Choice(options=["Build, test and tag", "Push"]))
    assert pane.submitted


@pytest.mark.parametrize("shown", ["Build, test and tag", "Build, Push", "Build, test and tag, Push, Deploy", "Push"])
def test_a_multi_select_review_with_other_items_is_refused(shown: str) -> None:
    pane = ReviewPane(["Delete", "Steps"], ["Build, test and tag", "Push", "Deploy", "Build"], True,
                      lambda picked: ["  Delete:    No", f"  Steps:     {shown}"])
    with pytest.raises(AnswerRefused) as refused:
        _run(pane, Choice(options=["Build, test and tag", "Push"]))
    assert refused.value.reason == "review_mismatch" and not pane.submitted


def test_two_questions_with_one_header_are_matched_by_position() -> None:
    pane = ReviewPane(["Delete", "Delete"], ["Yes", "No"], False, _lines("  Delete:    Yes", first="  Delete:    No"))
    _run(pane, Choice(option="Yes"))
    assert pane.submitted


def test_a_same_header_review_whose_last_line_is_another_answer_is_refused() -> None:
    pane = ReviewPane(["Delete", "Delete"], ["Yes", "No"], False, _lines("  Delete:    No", first="  Delete:    No"))
    with pytest.raises(AnswerRefused) as refused:
        _run(pane, Choice(option="Yes"))
    assert refused.value.reason == "review_mismatch" and not pane.submitted


def test_a_same_header_review_where_the_first_line_equals_the_answer_by_chance_is_refused() -> None:
    pane = ReviewPane(["Delete", "Delete"], ["Yes", "No"], False, _lines("  Delete:    Yes", first="  Delete:    No"))
    with pytest.raises(AnswerRefused) as refused:
        _run(pane, Choice(option="No"))
    assert refused.value.reason == "review_mismatch" and not pane.submitted


FULL_PROD, FULL_STAGE = "Delete the old backups from the production cluster", "Delete the old backups from the staging cluster"


def test_a_wrapped_twin_is_not_accepted_for_the_other_twin() -> None:
    pane = ReviewPane(["Delete", "Cluster"], [FULL_PROD, FULL_STAGE], False,
                      lambda picked: ["  Delete:    No", f"  Cluster:   {FULL_PROD}"], wrap_at=31)
    with pytest.raises(AnswerRefused) as refused:
        _run(pane, Choice(option=FULL_STAGE))
    assert refused.value.reason == "review_mismatch" and not pane.submitted


@pytest.mark.parametrize("label,shown", [("Cream", "Cream, and lock the door"), ("Yes", "Yes but only tomorrow")])
def test_a_review_that_runs_on_past_the_label_is_refused(label: str, shown: str) -> None:
    pane = ReviewPane(["Delete", "Pick"], [label, "No"], False, lambda picked: ["  Delete:    No", f"  Pick:      {shown}"],
                      descriptions=["The one.", "The other."])
    with pytest.raises(AnswerRefused) as refused:
        _run(pane, Choice(option=label))
    assert refused.value.reason == "review_mismatch" and not pane.submitted


def test_a_label_the_pane_wrapped_matches_its_whole_review_line() -> None:
    pane = ReviewPane(["Delete", "Cluster"], [FULL_PROD, FULL_STAGE], False,
                      lambda picked: ["  Delete:    No", f"  Cluster:   {FULL_STAGE}"], wrap_at=31)
    _run(pane, Choice(option=FULL_STAGE))
    assert pane.submitted


def test_only_a_label_ending_in_an_ellipsis_may_be_continued() -> None:
    from src.core.approvals.review_compare import Pick
    assert Pick("Staging cluster in the e…").accepts("Staging cluster in the east region")
    assert not Pick("Staging cluster in the e").accepts("Staging cluster in the east region")
    assert not Pick("Staging cluster in the e…", rivals=("Staging cluster in the east region",)).accepts("Staging cluster in the east region")


def test_a_review_with_very_many_identical_items_is_refused_fast() -> None:
    from src.core.approvals.review_compare import Pick, shows_picks
    started = time.monotonic()
    assert not shows_picks(", ".join(["Push"] * 16), [Pick("Push")] * 15, True)
    assert time.monotonic() - started < 1.0
