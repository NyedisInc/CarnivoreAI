from __future__ import annotations

import asyncio

import pytest

from src.core.claude_resume_argv import ProcessRow
from src.core.session_delivery import box_guard, input_box
from src.core.sessions import foreground_family, guarded_paste
from tests.python.session_delivery.test_gate_to_paste_wiring import (  # noqa: F401
    BODY, GatedPane, TYPED, _info, _send, _wrappers)

RULE = "─" * 80
PATH = "/Users/owner/Screenshot 2026-12-15 at 8.00.00 PM.png"


def _screen(first_row: str, *more: str) -> str:
    return "\n".join(["some earlier answer", RULE, first_row, *more, RULE, "  footer"])



def test_a_shell_mode_box_with_text_is_a_draft():
    assert input_box.draft_in_box(_screen("! ls -la")) is True


def test_an_empty_shell_mode_box_is_held_too():
    assert input_box.draft_in_box(_screen("! \x1b[7m \x1b[0m")) is True


def test_an_ordinary_empty_box_and_a_bang_inside_text_are_not_shell_mode():
    assert input_box.draft_in_box(_screen("❯ \x1b[2mTry \"fix it\"\x1b[0m")) is False
    assert input_box.shell_mode_box(_screen("❯ !important")) is False
    assert input_box.shell_mode_box(_screen("!important")) is False


def test_a_shell_mode_box_holds_the_send_through_the_real_wiring():
    pane = GatedPane()
    pane.box = "! ls"
    code = _send(pane, _info("claude-skip-permissions", "claude", "wrapper"))
    assert code == guarded_paste.INPUT_BOX_BUSY and pane.pasted is False



@pytest.mark.parametrize("body", [PATH, PATH.replace(" ", "\\ "), '"' + PATH + '"', "'" + PATH + "'"])
def test_a_lone_image_path_with_spaces_shows_as_the_placeholder_alone(body):
    assert box_guard.classify_box(_screen("❯ [Image #1]"), body) == box_guard.BOX_BODY


def test_an_image_path_with_spaces_and_a_key_typed_after_it_is_not_the_body():
    assert box_guard.classify_box(_screen("❯ [Image #1]x"), PATH) == box_guard.BOX_OTHER


def test_a_path_inside_a_sentence_stays_as_typed():
    body = "look at " + PATH + " please"
    assert box_guard.classify_box(_screen("❯ " + body), body) == box_guard.BOX_BODY



def test_the_process_family_outranks_the_recorded_family_and_a_profile_with_no_family():
    assert guarded_paste.declared_family("claude-skip-permissions", "claude", "launched", "codex") == "codex"
    assert guarded_paste.declared_family("no-family-profile", "claude", "derived_deepest", "codex") == "codex"
    assert guarded_paste.declared_family("claude-skip-permissions", "codex", "launched", "claude") == "claude"
    assert guarded_paste.declared_family("claude-skip-permissions", "codex", "launched", None) == "codex"


def test_the_family_is_read_off_the_process_tree():
    table = [ProcessRow(100, 1, "/bin/zsh -l"), ProcessRow(200, 100, "/Users/x/.local/bin/claude --chrome")]
    assert asyncio.run(foreground_family.measure({"pid": 100, "pane_current_command": "zsh"}, lambda: table)) == "claude"
    assert asyncio.run(foreground_family.measure({"pid": 100, "pane_current_command": "zsh"}, lambda: [ProcessRow(100, 1, "/bin/zsh -l")])) is None
    assert asyncio.run(foreground_family.measure({"pid": 100}, lambda: None)) is None
    assert asyncio.run(foreground_family.measure(None)) is None


def test_a_stale_claude_record_does_not_guard_a_pane_that_now_runs_codex(monkeypatch):
    async def codex_now(pane_row, read_table=None):
        return "codex"

    monkeypatch.setattr(foreground_family, "measure", codex_now)
    pane = GatedPane(typing=TYPED)
    assert _send(pane, _info("claude-skip-permissions", "claude", "launched")) is None
    assert pane.submitted == [BODY + TYPED]



def test_the_recorded_family_reaches_the_send():
    pane = GatedPane(typing=TYPED)
    assert _send(pane, _info("claude-skip-permissions", "codex", "launched")) is None
    assert pane.submitted == [BODY + TYPED]


def test_require_empty_input_reaches_the_send_for_a_family_that_is_not_compared():
    pane = GatedPane(typing=TYPED)
    options = guarded_paste.GateOptions(idle_only=True, require_empty_input=True)
    assert _send(pane, _info("claude-skip-permissions", "codex", "launched"), options) == guarded_paste.RETURNED_TO_BOX
    assert pane.enters == 0 and pane.submitted == []
