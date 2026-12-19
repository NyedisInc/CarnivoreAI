
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import List

import pytest

from src.core.approvals import answer as answer_module
from src.core.approvals import answer_all as driver
from src.core.approvals.answer import DOWN, ENTER, AnswerRefused, Choice, answer_dialog
from src.core.approvals.extract import extract_dialog

CLIPPED = (Path(__file__).resolve().parents[2] / "fixtures" / "approvals" / "claude_345" / "review-clipped-40x16.txt").read_text()
RULE = "─" * 40
LAST_QUESTION = "\n".join([RULE, "  Ask  One ✔   Two ✔   Fruit", "  Which fruit?", "  ❯ 1. Apple", "       a", "    2. Pear", "       b",
                           "    3. Type something else", "  enter to select · esc to cancel"])


class StuckPane:

    def __init__(self, before: str, after: str) -> None:
        self.screen, self.after, self.keys = before, after, []

    async def capture(self) -> str:
        return self.screen

    async def send(self, key: str) -> None:
        self.keys.append(key)
        if key == DOWN and "❯ 1. Apple" in self.screen:
            self.screen = self.screen.replace("❯ 1. Apple", "  1. Apple").replace("  2. Pear", "❯ 2. Pear")
            self.after = self.after.replace("  2. Pear", "❯ 2. Pear").replace("❯ 1. Apple", "  1. Apple") if self.after is not CLIPPED else self.after
        elif key == ENTER:
            self.screen = self.after


@pytest.fixture(autouse=True)
def short_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(answer_module, "REVIEW_POLL_SECONDS", 0.5)
    monkeypatch.setattr(driver, "KEY_TIMEOUT_SECONDS", 0.5)


def _answer(pane: StuckPane) -> List[str]:
    dialog = extract_dialog(pane.screen, "claude")
    assert dialog is not None
    asyncio.run(answer_dialog(family="claude", fingerprint=dialog.fingerprint, choice=Choice(option="Pear"),
                              capture=pane.capture, send=pane.send))
    return pane.keys


def test_a_clipped_review_is_not_a_success() -> None:
    pane = StuckPane(LAST_QUESTION, CLIPPED)
    with pytest.raises(AnswerRefused) as refused:
        _answer(pane)
    assert refused.value.reason == "submit_not_confirmed"


def test_a_lost_enter_leaves_the_question_and_is_not_a_success() -> None:
    pane = StuckPane(LAST_QUESTION, LAST_QUESTION)
    with pytest.raises(AnswerRefused) as refused:
        _answer(pane)
    assert refused.value.reason == "submit_not_confirmed"


def test_answer_all_does_not_take_a_clipped_review_for_a_submission() -> None:
    run = driver._Run.__new__(driver._Run)
    pane = StuckPane(CLIPPED, CLIPPED)
    run.capture, run.send = pane.capture, pane.send

    async def go() -> None:
        run.asked = type("A", (), {"questions": []})()
        run.n = 3
        await run.submit()

    with pytest.raises(AnswerRefused) as refused:
        asyncio.run(go())
    assert refused.value.reason == "submit_not_confirmed"
