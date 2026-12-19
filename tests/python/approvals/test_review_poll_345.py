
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


def test_the_review_is_waited_for_when_it_draws_late() -> None:
    pane = ReviewPane(["Delete", "Fruit"], ["Apple", "Pear"], False,
                      lambda picked: ["  Delete:    No", f"  Fruit:     {picked[0]}"], review_after_polls=4)
    _run(pane, Choice(option="Pear"))
    assert pane.submitted


def test_a_dialog_that_is_gone_ends_the_wait_at_once() -> None:
    pane = ReviewPane(["Fruit"], ["Apple", "Pear"], False, lambda picked: [], closes=False)
    original = pane.send

    async def closing_send(key: str) -> None:
        await original(key)
        if pane.state == "review":
            pane.state = "done"

    pane.send = closing_send  # type: ignore[method-assign]
    started = time.monotonic()
    _run(pane, Choice(option="Pear"))
    assert time.monotonic() - started < 1.0
