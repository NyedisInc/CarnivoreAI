
from __future__ import annotations

import json
import pathlib

import pytest

from src.core.session_delivery import box_guard, input_box

NBSP = " "
WIDTHS = (45, 80, 132)
STATUSES = ("none", "rule", "multi")
FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "box_rule_screens.json"


def _screen(width: int, rows, status: str, top: str = "") -> str:
    rule = "─" * width
    lines = ["  header text", "", top or rule, *rows, rule, "  ? for shortcuts"]
    if status == "rule":
        lines += [rule, "my-statusline  main  12%"]
    elif status == "multi":
        lines += ["  dir main", "  " + "─" * (width - 2), "  model 12%", "  " + "─" * (width - 2), "  cost 1.20"]
    return "\n".join(lines)


def _is_draft(screen: str) -> bool:
    return input_box.draft_in_box(screen) and box_guard.classify_box(screen, "something else") == box_guard.BOX_OTHER


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("width", WIDTHS)
def test_a_first_row_that_is_mostly_rule_characters_is_a_draft(width, status):
    for row in ("❯" + NBSP + "─" * (width - 14) + " my notes", "❯" + NBSP + "─" * (width - 2), "❯" + NBSP + "─" * 12 + " x"):
        assert _is_draft(_screen(width, [row], status)), row


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("width", WIDTHS)
def test_a_rule_line_then_a_bare_marker_row_is_a_draft(width, status):
    rows = ["❯" + NBSP + "words", "  " + "─" * 30, "  ❯ "]
    assert _is_draft(_screen(width, rows, status))
    rows = ["❯" + NBSP + "─" * (width - 4), "  ❯ "]
    assert _is_draft(_screen(width, rows, status))


def _scrolled(width: int, tail, status: str) -> str:
    top = "─" * 3 + " ↑ 12 more " + "─" * (width - 16)
    return _screen(width, ["  line 12", *tail], status, top=top)


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("width", WIDTHS)
def test_a_scrolled_draft_is_a_draft_over_every_status_line(width, status):
    assert _is_draft(_scrolled(width, ["  the end of my draft"], status))


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("width", WIDTHS)
def test_a_scrolled_draft_ending_in_a_long_run_is_a_draft(width, status):
    run = "  " + "─" * (width - 2)
    assert _is_draft(_scrolled(width, [run, run, "  " + "─" * 8], status))


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("width", WIDTHS)
def test_a_pasted_body_that_starts_with_a_rule_line_matches_itself(width, status):
    rule = "─" * 24
    screen = _screen(width, ["❯" + NBSP + rule, "  end"], status)
    assert box_guard.classify_box(screen, rule + "\nend") == box_guard.BOX_BODY
    assert box_guard.classify_box(screen, rule + "\nend and more") == box_guard.BOX_OTHER


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("width", WIDTHS)
def test_a_long_body_matches_itself_over_every_status_line(width, status):
    body = ("please check the landing branch " * 22)[:700].strip()
    wrapped = [body[i:i + width - 4] for i in range(0, len(body), width - 4)]
    rows = ["❯" + NBSP + wrapped[0], *("  " + part for part in wrapped[1:])]
    screen = _screen(width, rows, status)
    assert box_guard.classify_box(screen, "\n".join(wrapped)) == box_guard.BOX_BODY


@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("width", WIDTHS)
def test_an_empty_box_reads_empty_over_every_status_line(width, status):
    screen = _screen(width, ["❯" + NBSP], status)
    assert box_guard.classify_box(screen, "hello") == box_guard.BOX_EMPTY
    assert input_box.draft_in_box(screen) is False


def _fixture() -> list:
    return json.loads(FIXTURE.read_text())


def test_the_fixture_covers_the_shapes_and_stays_small():
    screens = _fixture()
    assert 20 <= len(screens) <= 30
    assert {s["want"] for s in screens} == {"draft", "empty", "body"}
    assert {s["status"] for s in screens} == set(STATUSES)


@pytest.mark.parametrize("case", _fixture(), ids=lambda case: case["id"])
def test_every_recorded_screen_reads_as_expected(case):
    screen, want = case["screen"], case["want"]
    if want == "draft":
        assert input_box.draft_in_box(screen) is True
        assert box_guard.classify_box(screen, case["body"]) == box_guard.BOX_OTHER
    elif want == "empty":
        assert input_box.draft_in_box(screen) is False
        assert box_guard.classify_box(screen, case["body"]) == box_guard.BOX_EMPTY
    else:
        assert box_guard.classify_box(screen, case["body"]) == box_guard.BOX_BODY
