
from __future__ import annotations

import pytest

from src.core.session_delivery import box_guard, input_box

NBSP = " "
WIDTHS = (40, 80, 132)


def _screen(width: int, *rows: str, status: bool = True, footer: bool = True) -> str:
    rule = "─" * width
    lines = ["  header text", "", rule, *rows, rule]
    if footer:
        lines.append("  ? for shortcuts")
    if status:
        lines += [rule, "my-statusline  main  12%"]
    return "\n".join(lines)


@pytest.mark.parametrize("width", WIDTHS)
def test_an_empty_box_under_a_status_rule_is_empty_and_without_one_still_empty(width):
    for status in (True, False):
        screen = _screen(width, "❯" + NBSP, status=status)
        assert box_guard.classify_box(screen, "hello") == box_guard.BOX_EMPTY
        assert input_box.draft_in_box(screen) is False


@pytest.mark.parametrize("width", WIDTHS)
def test_the_pasted_body_is_the_body_under_a_status_rule(width):
    screen = _screen(width, "❯" + NBSP + "hello there", "  second line")
    assert box_guard.classify_box(screen, "hello there\nsecond line") == box_guard.BOX_BODY
    assert box_guard.classify_box(screen, "hello there") == box_guard.BOX_OTHER


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("status", (True, False))
def test_a_real_draft_never_reads_as_empty(width, status):
    rule = "─" * width
    drafts = {
        "one line": ["❯" + NBSP + "half typed"],
        "multi line": ["❯" + NBSP + "line one", "  line two", "  line three"],
        "blank first line then a rule line": ["❯" + NBSP, "  " + rule[:20], "  text"],
        "blank first line then only a rule line": ["❯" + NBSP, "  " + rule[:20]],
        "rule line between lines": ["❯" + NBSP + "intro", "  " + rule[:30], "  end"],
        "a full-width rule line in the draft": ["❯" + NBSP, "  " + rule],
    }
    for name, rows in drafts.items():
        screen = _screen(width, *rows, status=status)
        assert box_guard.classify_box(screen, "something else") == box_guard.BOX_OTHER, name
        assert input_box.draft_in_box(screen) is True, name


@pytest.mark.parametrize("width", WIDTHS)
def test_a_body_that_contains_a_rule_line_is_still_the_body_under_a_status_rule(width):
    rule = "─" * 24
    screen = _screen(width, "❯" + NBSP + "intro", "  " + rule, "  end")
    assert box_guard.classify_box(screen, "intro\n" + rule + "\nend") == box_guard.BOX_BODY


@pytest.mark.parametrize("width", WIDTHS)
def test_a_scrolled_box_under_a_status_rule_is_read_from_its_own_rules(width):
    rule = "─" * width
    top = "─" * (width - 14) + " ↑ 7 more " + "─" * 3
    tail = "this is the end of a long pasted text"
    screen = "\n".join(["  header", top, "  middle row", "  " + tail, rule, "  ? for shortcuts", rule, "my-statusline"])
    assert box_guard.classify_box(screen, "start of it\nmiddle row\n" + tail) == box_guard.BOX_BODY
    assert box_guard.classify_box(screen, "start of it\nmiddle row\n" + tail + " x") == box_guard.BOX_OTHER
    assert input_box.draft_in_box(screen) is True


def test_shell_mode_under_a_status_rule_is_still_a_draft():
    screen = _screen(80, "!" + NBSP)
    assert input_box.shell_mode_box(screen) and input_box.draft_in_box(screen)
