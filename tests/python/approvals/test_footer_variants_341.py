
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.approvals.extract import extract_dialog
from src.core.attention.pane_markers import classify_pane_tail
from src.core.beast_prompts.engine import eligible_dialog
from src.core.session_permission_verify import detect_permission_dialog

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "approvals"
SUBAGENT = ["claude_2_1_341_subagent_perm_100.txt", "claude_2_1_341_subagent_perm_52.txt"]
PROMPT = "Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n"


def _eligible(dialog: object) -> object:
    return eligible_dialog(SimpleNamespace(stale=False, evidence=SimpleNamespace(startup_screen=None, dialog=dialog)))


@pytest.mark.parametrize("name", SUBAGENT)
def test_a_permission_prompt_under_a_running_subagent_is_seen_everywhere(name: str) -> None:
    text = (FIXTURES / name).read_text()
    dialog = extract_dialog(text, "claude")
    assert dialog is not None and dialog.kind == "permission"
    assert _eligible(dialog) is not None
    assert classify_pane_tail(text.splitlines()).permission_dialog is True


@pytest.mark.parametrize("hints", [
    "tab to amend · ctrl+x ctrl+k twice to stop background agents · esc to cancel",
    "tab to amend · ctrl+x ctrl+k twic… · esc to cancel",
    "tab to amend · ctrl+x r to report unw… · esc to cancel",
    "tab to amend · ctrl+x r to report unwanted prompt · ctrl+x ctrl+k twice to stop background agents · esc to cancel",
])
def test_footer_hints_between_amend_and_cancel_are_a_permission_prompt(hints: str) -> None:
    assert extract_dialog(PROMPT + " " + hints + "\n", "claude").kind == "permission"
    assert detect_permission_dialog(" " + hints) is True


def test_a_footer_without_the_cancel_hint_is_not_a_permission_prompt() -> None:
    assert detect_permission_dialog(" tab to amend · ctrl+x ctrl+k twice to stop background agents") is not True


def test_the_footer_pattern_is_linear() -> None:
    from src.core.approvals.extract import _CLAUDE_FOOTER
    line = " " + " · ".join(["ctrl+x r to report unw…"] * 2000) + " x"
    start = time.perf_counter()
    assert _CLAUDE_FOOTER.match(line) is None
    assert time.perf_counter() - start < 0.5


def test_an_ask_is_never_a_permission_prompt() -> None:
    text = (FIXTURES / "claude_ask_2_1_341_52.txt").read_text()
    dialog = extract_dialog(text, "claude")
    assert dialog is None or dialog.kind != "permission"
    assert classify_pane_tail(text.splitlines()).permission_dialog is not True


def test_a_wrapped_permission_footer_is_still_the_live_dialog() -> None:
    text = PROMPT + " Esc to cancel · Tab to amend · ctrl+e to\n explain\n"
    dialog = extract_dialog(text, "claude")
    assert dialog is not None and dialog.kind == "permission"


def test_an_ask_quoted_above_an_input_box_is_not_a_dialog() -> None:
    assert extract_dialog((FIXTURES / "claude_2_1_341_quoted_ask.txt").read_text(), "claude") is None
