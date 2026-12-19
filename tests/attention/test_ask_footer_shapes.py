
from __future__ import annotations

from pathlib import Path
from typing import List

import pytest

from src.core.approvals.extract import extract_dialog
from src.core.attention.pane_markers import classify_pane_tail

FOLDER = Path(__file__).resolve().parents[1] / "fixtures" / "approvals" / "claude_341"
ASK_SHAPES = ("one", "one-free", "one-typed", "sel", "multi1", "multi2", "multi2c", "multi2free", "multi2next", "multi3", "submit")
PERMISSION_SHAPES = ("bash", "bash-down", "write", "write-down")
UNREAD_PERMISSION_SHAPES = ("fetch", "fetch-down")


def _names(shapes: tuple, prefix: str = "2.1.") -> List[str]:
    out = []
    for path in sorted(FOLDER.glob(f"{prefix}*.txt")):
        shape = path.stem.split("-", 1)[1].rsplit("-", 1)[0]
        if shape in shapes:
            out.append(path.name)
    return out


def _read(name: str) -> str:
    return (FOLDER / name).read_text()


@pytest.mark.parametrize("name", _names(ASK_SHAPES))
def test_every_ask_shape_reads_as_a_question_with_a_cursor(name: str) -> None:
    text = _read(name)
    verdict = classify_pane_tail(text.splitlines())
    assert verdict.question_dialog is True
    dialog = extract_dialog(text, "claude")
    assert dialog is not None and dialog.kind == "ask_user_question" and dialog.cursor is not None
    assert all("esc to cancel" not in r.label.lower() and "to submit" not in r.label.lower() for r in dialog.rows)


@pytest.mark.parametrize("name", _names(PERMISSION_SHAPES))
def test_every_permission_prompt_stays_a_permission_prompt(name: str) -> None:
    text = _read(name)
    verdict = classify_pane_tail(text.splitlines())
    assert verdict.permission_dialog is True and verdict.question_dialog is not True
    dialog = extract_dialog(text, "claude")
    assert dialog is not None and dialog.kind == "permission"


@pytest.mark.parametrize("name", [p.name for p in sorted(FOLDER.glob("2.1.341-menu-*.txt"))])
def test_claude_menus_are_never_a_question(name: str) -> None:
    text = _read(name)
    assert classify_pane_tail(text.splitlines()).question_dialog is not True
    dialog = extract_dialog(text, "claude")
    assert dialog is None or dialog.kind != "ask_user_question"


@pytest.mark.parametrize("name", _names(UNREAD_PERMISSION_SHAPES))
def test_the_fetch_prompt_is_never_a_question(name: str) -> None:
    text = _read(name)
    assert classify_pane_tail(text.splitlines()).question_dialog is not True
    dialog = extract_dialog(text, "claude")
    assert dialog is None or dialog.kind != "ask_user_question"


def test_a_hint_followed_by_a_thousand_spaces_is_read_in_bounded_time() -> None:
    import time

    from src.core.attention.ask_footer import footer_segments

    started = time.monotonic()
    for text in ("enter to select" + " " * 1000, "enter to select" + " " * 1000 + "x", "·" * 5000 + "enter to select",
                 ("enter to select · " * 500) + "esc to cancel" + " " * 1000):
        footer_segments(text)
    assert time.monotonic() - started < 0.5


@pytest.mark.parametrize("text", [
    "space to toggle · esc to cancel",
    "←/→ to switch · enter to select · esc to cancel",
    "←/→ to switch · space to toggle · esc to cancel",
    "enter to submit · ctrl+g to edit in Vim · esc to cancel",
    "enter to confirm · ctrl+g to edit in Vim · esc to cancel",
    "enter to confirm · esc to cancel",
    "Enter to select · Tab/Arrow keys to navigate · Esc to cancel",
])
def test_every_measured_footer_shape_is_a_list_of_known_hints(text: str) -> None:
    from src.core.attention.ask_footer import footer_segments

    assert footer_segments(text) is not None


@pytest.mark.parametrize("text", [
    "esc to cancel", "enter to select", "enter to select · esc to close", "tab to amend · esc to cancel",
    "enter to select · s to use this session only · esc to cancel",
])
def test_other_hint_lines_are_not_ask_footers(text: str) -> None:
    from src.core.attention.ask_footer import footer_segments

    assert footer_segments(text) is None


def test_the_trust_dialog_footer_is_not_an_ask_footer() -> None:
    from src.core.attention.ask_footer import ask_footer_start

    trust = ["  Do you trust the files in this folder?", "  ❯ 1. Yes, I trust this folder", "    2. No, exit", "  enter to confirm · esc to cancel"]
    assert ask_footer_start(trust) is None
    ask = ["  Ask · Pick", "  Which?", "  ❯ 1. A", "    2. Type something else", "  enter to confirm · esc to cancel"]
    assert ask_footer_start(ask) == (4, 1)
