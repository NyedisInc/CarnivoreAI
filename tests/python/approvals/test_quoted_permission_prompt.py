
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

from src.core.approvals.answer import AnswerRefused, Choice, answer_dialog
from src.core.approvals.extract import extract_dialog
from src.core.beast_prompts.engine import eligible_dialog

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "approvals"
QUOTED = FIXTURES / "claude_2_1_341_quoted_permission.txt"


def test_a_quoted_prompt_above_an_input_box_is_not_a_dialog() -> None:
    text = QUOTED.read_text()
    dialog = extract_dialog(text, "claude")
    assert dialog is None
    observation = SimpleNamespace(stale=False, evidence=SimpleNamespace(startup_screen=None, dialog=dialog))
    assert eligible_dialog(observation) is None
    sent: List[str] = []

    async def capture() -> str:
        return text

    async def send(keys: str) -> None:
        sent.append(keys)

    with pytest.raises(AnswerRefused):
        asyncio.run(answer_dialog(family="claude", fingerprint="x", choice=Choice(plain="yes"), capture=capture, send=send))
    assert sent == []


def test_the_live_prompt_with_the_same_words_is_still_a_dialog() -> None:
    live = (FIXTURES / "claude_341" / "2.1.341-bash-100.txt").read_text()
    dialog = extract_dialog(live, "claude")
    assert dialog is not None and dialog.kind == "permission"
