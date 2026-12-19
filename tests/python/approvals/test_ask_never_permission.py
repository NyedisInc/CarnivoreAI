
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
WRAPPED = [f"claude_2_1_341_wrap_{n}.txt" for n in (
    "one-free-40", "one-free-46", "one-free-52", "multi2free-40", "multi2free-46", "multi2free-52")]


@pytest.mark.parametrize("name", WRAPPED)
def test_a_wrapped_ask_footer_is_not_a_dialog_beast_can_answer(name: str) -> None:
    text = (FIXTURES / name).read_text()
    dialog = extract_dialog(text, "claude")
    assert dialog is None or dialog.kind != "permission"
    observation = SimpleNamespace(stale=False, evidence=SimpleNamespace(startup_screen=None, dialog=dialog))
    assert eligible_dialog(observation) is None
    sent: List[str] = []

    async def capture() -> str:
        return text

    async def send(keys: str) -> None:
        sent.append(keys)

    fingerprint = dialog.fingerprint if dialog is not None else "unread"
    with pytest.raises(AnswerRefused):
        asyncio.run(answer_dialog(family="claude", fingerprint=fingerprint, choice=Choice(plain="yes"), capture=capture, send=send))
    assert sent == []
