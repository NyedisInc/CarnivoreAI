from __future__ import annotations

import pytest

from src.core.session_delivery import box_guard, input_box
from src.core.session_delivery.box_guard import BOX_BODY, BOX_OTHER, BOX_UNREAD

W = 80
RULE = "─" * W
TOP_MORE = "─── ↑ 5 more " + "─" * (W - 15)
WORDS = ("alpha bravo charlie delta " * 40).strip()
BODY = WORDS[:519].strip()


def _wrap(text: str, width: int = W - 2) -> list[str]:
    rows, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > width:
            rows.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    return rows + [cur]


def _scrolled(body: str, room: int, *, bottom: bool, typed: str = "") -> str:
    rows = _wrap(body + typed)
    shown, hidden = rows[-room:], max(0, len(rows) - room)
    top = TOP_MORE.replace("5", str(hidden))
    tail = [RULE, "  ⏵⏵ auto mode on (shift+tab to cycle)"] if bottom else [""]
    return "\n".join(["▎ Auto mode is now Claude Code's default", "", top, *["  " + r for r in shown], *tail])


@pytest.mark.parametrize("bottom, room", [(True, 7), (False, 3), (True, 5)])
def test_a_scrolled_box_showing_the_end_of_the_body_is_the_body(bottom, room):
    assert box_guard.classify_box(_scrolled(BODY, room, bottom=bottom), BODY) == BOX_BODY


@pytest.mark.parametrize("bottom, room", [(True, 7), (False, 3)])
def test_a_key_typed_into_a_scrolled_box_is_still_caught(bottom, room):
    assert box_guard.classify_box(_scrolled(BODY, room, bottom=bottom, typed=" and more words"), BODY) == BOX_OTHER
    assert box_guard.classify_box(_scrolled(BODY, room, bottom=bottom, typed="x"), BODY) == BOX_OTHER


def test_a_scrolled_box_missing_a_deleted_last_character_is_not_the_body():
    assert box_guard.classify_box(_scrolled(BODY[:-1], 4, bottom=True), BODY) == BOX_OTHER


def test_a_box_that_merely_equals_a_suffix_of_the_body_is_not_the_body():
    suffix = BODY[-120:]
    screen = "\n".join(["history", RULE, "❯ " + suffix, RULE, "  footer"])
    assert box_guard.classify_box(screen, BODY) == BOX_OTHER


def test_a_scrolled_view_needs_enough_text_to_vouch_for_the_body():
    assert box_guard.classify_box(_scrolled("tiny", 3, bottom=True), "a longer body than tiny, that ends in tiny") == BOX_OTHER


def test_the_scrolled_text_counts_as_text_for_the_empty_box_checks():
    screen = _scrolled(BODY, 3, bottom=False)
    assert input_box.box_text(screen) not in (None, "")
    assert input_box.draft_in_box(screen)


def test_a_top_rule_with_its_marker_row_under_it_is_not_scrolled():
    screen = "\n".join(["answer", TOP_MORE, "❯ typed words", RULE, "footer"])
    assert input_box.scrolled_view(screen) is None
    assert not input_box.draft_in_box("\n".join(["answer", RULE, "plain text row", RULE, "footer"]))


def test_a_scrolled_screen_with_no_box_at_all_stays_unread():
    assert box_guard.classify_box("zsh prompt\n$ ls", BODY) == BOX_UNREAD


@pytest.mark.parametrize("box, body", [
    ("[Image #1]", "/tmp/shot.png"),
    ("[Image #3]", "/Users/x/My.PNG"),
    ("look at [Image #2] please", "look at /tmp/a/b.jpeg please"),
    ("[Image #1] [Image #2]", "/tmp/a.png /tmp/b.webp"),
    ("café naïve", "café naïve"),
    ("ab cd", "a​b c⁠d"),
    ("ab cd", "a­b c﻿d"),
    ("[Pasted text #2 +1 line]", "line one\nline two"),
    ("[Pasted text #2 +2 lines]", "a\nb\nc"),
])
def test_legitimate_bodies_are_equal_to_what_claude_shows(box, body):
    assert input_box.box_equals_body(box, body)


@pytest.mark.parametrize("box, body", [
    ("[Image #1] and more", "/tmp/shot.png"),
    ("[Image #1]x", "/tmp/shot.png"),
    ("[Image #1]", "/tmp/shot.png and a note"),
    ("[Pasted text #2 +1 line] typed", "line one\nline two"),
    ("[Pasted text #2 +2 lines]", "line one\nline two"),
    ("[Pasted text #2]", "short body"),
    ("cafe naive typed", "café naïve"),
])
def test_the_normalized_comparison_still_refuses_extra_text(box, body):
    assert not input_box.box_equals_body(box, body)


def test_a_truecolor_two_is_not_dim():
    line = "❯ \x1b[38;2;10;2;30mhello\x1b[39m world"
    assert input_box.box_text("\n".join([RULE, line, RULE])) == "hello world"
    palette = "❯ \x1b[38;5;2mgreen\x1b[0m done"
    assert input_box.box_text("\n".join([RULE, palette, RULE])) == "green done"
    assert input_box.box_text("\n".join([RULE, "❯ \x1b[2mhint\x1b[22m typed", RULE])) == "typed"
    assert input_box.box_text("\n".join([RULE, "❯ \x1b[48;2;0;0;2m\x1b[2mhint\x1b[0mtyped", RULE])) == "typed"


def _open_bottom(*rows: str) -> str:
    return "\n".join(["▎ Auto mode is now Claude Code's default", "", "                       ◐ medium · /effort", RULE, *rows])


def test_a_box_whose_bottom_rule_is_below_the_last_row_is_classified_by_its_text():
    body = "日本語テキスト" * 12
    screen = _open_bottom("❯ " + body[:40], "  " + body[40:80], "  " + body[80:])
    assert box_guard.classify_box(screen, body) == BOX_BODY
    assert box_guard.classify_box(screen.rstrip() + " typed", body) == BOX_OTHER


def test_the_open_bottom_shape_is_never_read_as_an_empty_box_or_a_draft():
    screen = _open_bottom("❯ ")
    assert input_box.open_bottom_view(screen) is None
    assert box_guard.classify_box(screen, "x") == BOX_UNREAD
    assert not input_box.draft_in_box(_open_bottom("❯ some words"))
    assert input_box.box_text(_open_bottom("❯ some words")) is None


def test_the_cursor_cell_on_the_first_character_of_a_hint_is_not_text():
    row = "\x1b[38;5;248m❯\xa0\x1b[7m\x1b[39mP\x1b[0;2mress up to edit queued messages\x1b[0m"
    screen = "\n".join(["history", RULE, row, RULE, "footer"])
    assert input_box.box_text(screen) == ""
    assert not input_box.draft_in_box(screen)
    idle = "❯\xa0\x1b[7m\x1b[2mT\x1b[0;2mry \"fix the bug\"\x1b[0m"
    assert input_box.box_text("\n".join([RULE, idle, RULE])) == ""


def test_a_typed_character_under_the_cursor_is_still_text():
    typed = "❯\xa0hello\x1b[7mw\x1b[0m"
    assert input_box.box_text("\n".join([RULE, typed, RULE])) == "hellow"
    assert input_box.draft_in_box("\n".join([RULE, typed, RULE]))
