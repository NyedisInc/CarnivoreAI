
from __future__ import annotations

import asyncio
from typing import Callable, List

import pytest

from src.core.approvals.answer import AnswerRefused, Choice, answer_dialog
from src.core.approvals.extract import extract_dialog
from tests.python.approvals.review_pane_341 import ReviewPane


def _run(pane: ReviewPane, choice: Choice) -> None:
    dialog = extract_dialog(pane.screen(), "claude")
    assert dialog is not None
    asyncio.run(answer_dialog(family="claude", fingerprint=dialog.fingerprint, choice=choice, capture=pane.capture, send=pane.send))


def test_a_multi_select_ticks_what_a_cut_label_stands_for() -> None:
    full = "Delete the old backups from the production cluster"
    pane = ReviewPane(["Steps"], [full, "Keep them"], True, lambda picked: [], wrap_at=31, closes=True)
    _run(pane, Choice(options=[full]))
    assert pane.ticks == [True, False] and pane.submitted


def test_a_multi_select_never_succeeds_when_a_wanted_box_stays_unticked() -> None:
    pane = ReviewPane(["Steps"], ["Alpha", "Beta"], True, lambda picked: [], closes=True)

    async def deaf_send(key: str) -> None:
        if key != " ":
            await pane.send(key)

    dialog = extract_dialog(pane.screen(), "claude")
    assert dialog is not None
    with pytest.raises(AnswerRefused) as refused:
        asyncio.run(answer_dialog(family="claude", fingerprint=dialog.fingerprint, choice=Choice(options=["Beta"]),
                                  capture=pane.capture, send=deaf_send))
    assert refused.value.reason == "toggle_failed" and not pane.submitted
