
from __future__ import annotations

import pytest

from src.core.session_delivery import input_box

RULE = "─" * 40
NBSP = " "


def _screen(*rows: str) -> str:
    return "\n".join(["status", RULE, *rows, RULE, "footer"])


def test_no_box_is_none_not_empty():
    assert input_box.box_text("just a shell prompt\n$ ") is None
    assert input_box.box_text("status\n" + RULE + "\n> only one rule") is None


def test_an_empty_box_is_the_empty_string_and_the_dim_hint_is_not_text():
    assert input_box.box_text(_screen("❯" + NBSP)) == ""
    hint = "❯" + NBSP + '\x1b[2mTry "how do I log an error?"\x1b[0m'
    assert input_box.box_text(_screen(hint)) == ""
    queued = "❯" + NBSP + "\x1b[2;3mPress up to edit queued messages\x1b[22;23m"
    assert input_box.box_text(_screen(queued)) == ""


def test_text_after_a_dim_run_is_kept_and_continuation_rows_join():
    rows = ("❯" + NBSP + "\x1b[2mhint\x1b[0mfirst words", "  and the wrap")
    assert input_box.box_text(_screen(*rows)) == "first words\n  and the wrap"


@pytest.mark.parametrize("box, body, expected", [
    ("hello world", "hello world", True),
    ("hello\n  world", "hello world", True),
    ("a    b", "a\tb", True),
    ("hello world X", "hello world", False),
    ("", "hello", False),
    (None, "hello", False),
])
def test_box_equals_body(box, body, expected):
    assert input_box.box_equals_body(box, body) is expected


def test_a_collapsed_paste_matches_its_predicted_placeholder_only():
    body = "one\ntwo\nthree\nfour"
    assert input_box.collapses(body)
    assert input_box.box_equals_body("[Pasted text #4 +3 lines]", body)
    assert not input_box.box_equals_body("[Pasted text #4 +9 lines]", body)
    assert not input_box.box_equals_body("[Pasted text #4 +3 lines] X", body)
    assert not input_box.box_equals_body("[Pasted text #4 +3 lines]", "short")
    long_line = "x" * 801
    assert input_box.box_equals_body("[Pasted text #1]", long_line)
    assert not input_box.collapses("x" * 800)


def test_box_holds_body_beside_a_typed_key():
    assert input_box.box_holds_body("hello world X", "hello world")
    assert input_box.box_holds_body("[Pasted text #2 +3 lines]X", "a\nb\nc\nd")
    assert not input_box.box_holds_body("", "hello")
    assert not input_box.box_holds_body(None, "hello")


def test_a_codex_screen_with_turn_separators_is_not_a_claude_box():
    sep = "─ Worked for 2s " + "─" * 40
    codex = "\n".join([sep, "› second", "• done", sep, "› "])
    assert input_box.box_text(codex) == "› second\n• done"
    assert input_box.guards_box(input_box.family_for("codex")) is False


def test_family_for_picks_the_guard_family():
    assert input_box.family_for("codex") == input_box.FAMILY_CODEX
    assert input_box.family_for("claude") == input_box.family_for(None) == input_box.family_for("") == input_box.FAMILY_CLAUDE
    assert input_box.family_for("gemini") is None
    assert input_box.guards_box(input_box.FAMILY_CLAUDE) and not input_box.guards_box(None)


def test_a_body_that_contains_a_rule_line_does_not_split_the_box():
    body_rows = ("❯" + NBSP + "intro", "  " + RULE, "  end")
    assert input_box.box_text(_screen(*body_rows)) is not None
    assert input_box.box_equals_body(input_box.box_text(_screen(*body_rows)), "intro\n" + RULE + "\nend")


_CLIPPED = "\n".join(["  " + " ".join(["word"] * 7)] * 14 + ["  word word word word word word", RULE, "  user@host:~", "  footer"])


def test_a_box_taller_than_the_pane_reads_as_no_box_but_as_a_clipped_tail():
    assert input_box.box_text(_CLIPPED) is None
    tail = input_box.clipped_tail(_CLIPPED)
    assert tail is not None and input_box.tail_of_body(tail, " ".join(["word"] * 110))


def test_a_clipped_tail_with_a_key_typed_after_the_body_is_not_the_body():
    typed = _CLIPPED.replace("word word word word word word\n", "word word word word word wordX\n")
    assert not input_box.tail_of_body(input_box.clipped_tail(typed), " ".join(["word"] * 110))


@pytest.mark.parametrize("screen", [
    "just a shell\n$ ",
    "\n".join(["banner", "", RULE, "Do you want to proceed?"]),
    "\n".join([RULE, "1. Yes"]),
])
def test_other_one_rule_screens_are_not_a_clipped_box(screen):
    assert input_box.clipped_tail(screen) is None


def test_a_short_tail_cannot_vouch_for_a_body():
    assert not input_box.tail_of_body("ab", "xxab") and not input_box.tail_of_body(None, "x")
