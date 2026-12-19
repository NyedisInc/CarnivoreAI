from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "chat_e2e"))
from fake_dialogs import AskDialog, PermissionDialog, PlanDialog, wrap_lines  # noqa: E402

from src.core.approvals.extract import extract_dialog  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "approvals"


def shape(text: str) -> Dict[str, Any]:
    d = extract_dialog(text, "claude")
    assert d is not None, "the extractor found no dialog"
    return {"kind": d.kind, "multi": d.multi_select, "cursor": d.cursor, "question_index": d.question_index,
            "roles": [(r.role, r.checked, bool(r.description)) for r in d.rows], "tabs": [(t.title, t.answered) for t in d.tabs]}


def option(label: str, desc: str) -> Dict[str, str]:
    return {"label": label, "description": desc}


FRUIT = {"header": "Fruit", "question": "Which fruit do you want?", "multiSelect": False, "options": [option("Apple", "A crisp apple."), option("Pear", "A soft pear.")]}
TOP = {"header": "Toppings", "question": "Which toppings do you want?", "multiSelect": True,
       "options": [option("Cream", "Whipped cream on top."), option("Nuts", "Chopped nuts on top."), option("Honey", "A drizzle of honey.")]}
NUM = {"header": "Number", "question": "What is your favorite number?", "multiSelect": False, "options": [option("7", "The number seven."), option("9", "The number nine.")]}


def fake(d: Any) -> str:
    return "\n".join(d.lines())


def two_questions(keys: List[str]) -> AskDialog:
    d = AskDialog([FRUIT, TOP])
    for k in keys:
        d.key(k)
    return d


@pytest.mark.parametrize("fixture,keys", [
    ("claude_2_1_341_multi-q1.txt", []),
    ("claude_2_1_341_multi-q2-select.txt", ["enter"]),
    ("claude_2_1_341_multi-review.txt", ["enter", "space", "down", "space", "down", "down", "down"]),
    ("claude_2_1_341_multi-submit.txt", ["enter", "space", "down", "space", "down", "down", "down", "enter"]),
])
def test_a_multi_question_ask_reads_like_the_real_screen(fixture: str, keys: List[str]) -> None:
    assert shape(fake(two_questions(keys))) == shape((FIX / fixture).read_text())


def test_a_lone_ask_and_its_typed_free_text_read_like_the_real_screens() -> None:
    d = AskDialog([NUM])
    assert shape(fake(d)) == shape((FIX / "claude_2_1_341_single-100.txt").read_text())
    d.key("down"), d.key("down")
    for ch in "forty":
        d.key("text:" + ch)
    assert shape(fake(d)) == shape((FIX / "claude_2_1_341_free-typed.txt").read_text())
    assert d.key("enter") == {"answers": {"Number": "forty"}}


def test_the_review_screen_aligns_the_answers_as_claude_does() -> None:
    lines = fake(two_questions(["enter", "space", "down", "space", "down", "down", "down", "enter"])).splitlines()
    real = (FIX / "claude_2_1_341_multi-submit.txt").read_text().splitlines()
    assert [l for l in lines if l.strip().startswith(("Fruit:", "Toppings:"))] == [l for l in real if l.strip().startswith(("Fruit:", "Toppings:"))]


def test_the_permission_prompt_and_the_plan_read_like_the_real_screens() -> None:
    assert shape(fake(PermissionDialog("touch rigfile"))) == shape((FIX / "claude_permission.txt").read_text())
    assert shape(fake(PlanDialog(["Plan", "", "- one step"]))) == shape((FIX / "claude_plan_narrow.txt").read_text())


@pytest.mark.parametrize("width", [40, 52, 80])
def test_a_narrow_pane_wraps_at_words_so_the_extractor_still_reads_every_row(width: int) -> None:
    d = two_questions(["enter"])
    plain = shape(fake(d))
    wrapped = extract_dialog("\n".join(wrap_lines(d.lines(), width)), "claude")
    assert wrapped is not None and [(r.role, r.checked) for r in wrapped.rows] == [(r[0], r[1]) for r in plain["roles"]]
    assert all(len(line) <= width for line in wrap_lines(d.lines(), width))


def test_the_finished_multi_select_ask_answers_with_every_tick() -> None:
    d = two_questions(["enter", "space", "down", "space", "down", "down", "down", "enter"])
    assert d.key("enter") == {"answers": {"Fruit": "Apple", "Toppings": {"Cream", "Nuts"}}}
