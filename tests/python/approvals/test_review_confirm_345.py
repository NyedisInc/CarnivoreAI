
from __future__ import annotations

import asyncio
from typing import List

import pytest

from src.core.approvals.answer import DOWN, ENTER, AnswerRefused, Choice, answer_dialog
from src.core.approvals.extract import extract_dialog

RULE = "─" * 80
STRIP = "  Ask  Delete ✔   Toppings ✔   Fruit {tick}  Submit"


class ThreeQuestionPane:

    def __init__(self, review_lines: List[str], stuck: bool = False) -> None:
        self.state, self.cursor, self.keys, self.review_lines, self.stuck = "q", 0, [], review_lines, stuck
        self.submitted = False

    def screen(self) -> str:
        if self.state == "done":
            return "⏺ Answered Claude's questions:\n❯ \n" + RULE
        if self.state == "q":
            rows = ["Apple", "Pear", "Type something else"]
            body = [f"  {'❯ ' if i == self.cursor else '  '}{i + 1}. {r}" for i, r in enumerate(rows)]
            return "\n".join(["", RULE, STRIP.format(tick=" "), "", "  Which fruit do you want?", *body, "",
                              "  ↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel"])
        return "\n".join(["", RULE, STRIP.format(tick="✔"), "", *self.review_lines, "",
                          f"  {'❯ ' if self.cursor == 0 else '  '}1. Submit answers", f"  {'❯ ' if self.cursor == 1 else '  '}2. Cancel", "",
                          "  ↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel"])

    async def capture(self) -> str:
        return self.screen()

    async def send(self, key: str) -> None:
        self.keys.append(key)
        if key == DOWN:
            self.cursor = min(self.cursor + 1, 1 if self.state == "review" else 2)
        elif key == ENTER and self.state == "q":
            self.state, self.cursor = "review", 0
        elif key == ENTER and self.state == "review" and self.cursor == 0 and not self.stuck:
            self.state, self.submitted = "done", True


def _answer(pane: ThreeQuestionPane, option: str) -> None:
    dialog = extract_dialog(pane.screen(), "claude")
    assert dialog is not None and dialog.question_index == 3
    asyncio.run(answer_dialog(family="claude", fingerprint=dialog.fingerprint, choice=Choice(option=option),
                              capture=pane.capture, send=pane.send))


def _review(fruit: str = "Pear", delete: str = "No") -> List[str]:
    return [f"  Delete:    {delete}", "  Toppings:  Nuts", f"  Fruit:     {fruit}"]


def test_the_untitled_review_is_submitted_when_it_matches() -> None:
    pane = ThreeQuestionPane(_review())
    _answer(pane, "Pear")
    assert pane.submitted and pane.keys.count(ENTER) == 2


def test_a_review_that_lists_another_answer_is_never_submitted() -> None:
    pane = ThreeQuestionPane(_review(fruit="Apple"))
    with pytest.raises(AnswerRefused) as refused:
        _answer(pane, "Pear")
    assert refused.value.reason == "review_mismatch" and not pane.submitted and pane.keys.count(ENTER) == 1


def test_a_review_that_says_not_answered_for_an_answered_question_is_never_submitted() -> None:
    pane = ThreeQuestionPane(_review(delete="Not answered"))
    with pytest.raises(AnswerRefused) as refused:
        _answer(pane, "Pear")
    assert refused.value.reason == "review_mismatch" and not pane.submitted


def test_a_submit_that_claude_did_not_take_is_not_a_success() -> None:
    pane = ThreeQuestionPane(_review(), stuck=True)
    with pytest.raises(AnswerRefused) as refused:
        _answer(pane, "Pear")
    assert refused.value.reason == "submit_not_confirmed" and not pane.submitted


def test_a_typed_answer_is_checked_against_the_review_too() -> None:
    pane = ThreeQuestionPane(_review(fruit='"Kiwi"'))
    dialog = extract_dialog(pane.screen(), "claude")
    assert dialog is not None
    from src.core.approvals.review_compare import review_agrees
    assert review_agrees(dialog, [], "Kiwi", [("Delete", "No"), ("Toppings", "Nuts"), ("Fruit", '"Kiwi"')])
    assert not review_agrees(dialog, [], "Kiwi", [("Delete", "No"), ("Toppings", "Nuts"), ("Fruit", "Fig")])


CUT = ["Delete the old backups from the", "Delete the old backups from the", "Keep them"]


def _ambiguous_screen(labels: List[str]) -> str:
    rows = [f"  {'❯ ' if i == 0 else '  '}{i + 1}. {label}" for i, label in enumerate(labels)]
    return "\n".join(["", RULE, "  Ask · Plan", "", "  Which backups?", *rows, f"    {len(labels) + 1}. Type something else", "",
                      "  ↑/↓ to navigate · enter to select · esc to cancel"])


def test_two_options_cut_to_the_same_text_are_never_picked_by_the_first_match() -> None:
    screen = _ambiguous_screen(CUT)
    dialog = extract_dialog(screen, "claude")
    assert dialog is not None and dialog.index_of(CUT[0]) is None and dialog.index_of("Keep them") == 2
    sent: List[str] = []

    async def capture() -> str:
        return screen

    async def send(key: str) -> None:
        sent.append(key)

    with pytest.raises(AnswerRefused) as refused:
        asyncio.run(answer_dialog(family="claude", fingerprint=dialog.fingerprint, choice=Choice(option=CUT[0]), capture=capture, send=send))
    assert refused.value.reason == "ambiguous_option" and sent == []
    with pytest.raises(AnswerRefused) as multi:
        asyncio.run(answer_dialog(family="claude", fingerprint=dialog.fingerprint, choice=Choice(options=[CUT[1]]), capture=capture, send=send))
    assert multi.value.reason in ("ambiguous_option", "not_multi_select") and sent == []


def test_full_labels_at_a_wide_pane_still_pick_their_own_row() -> None:
    wide = ["Delete the old backups from the production cluster", "Delete the old backups from the staging cluster", "Keep them"]
    screen = _ambiguous_screen(wide)
    dialog = extract_dialog(screen, "claude")
    assert dialog is not None
    assert dialog.index_of(wide[0]) == 0 and dialog.index_of(wide[1]) == 1
    assert dialog.index_of("Delete the old backups from the staging") == 1
