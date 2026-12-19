
from __future__ import annotations

from src.core.attention.codex_pane import classify_codex_pane

DUST_IN_HEAD = "›⠁Ask Codex to do anything⡀"
CLEAN_REST = "› Ask Codex to do anything"


def test_dust_free_core_matches_even_with_braille_in_the_head():
    facts = classify_codex_pane(DUST_IN_HEAD)
    assert facts.resting_prompt is True


def test_clean_resting_prompt_matches():
    facts = classify_codex_pane(CLEAN_REST)
    assert facts.resting_prompt is True
    assert facts.approval_dialog is False


def test_a_spinner_in_the_title_is_working_not_resting():
    facts = classify_codex_pane(CLEAN_REST, pane_title="⠋ working")
    assert facts.working_marker is True
    assert facts.resting_prompt is False


def test_esc_to_interrupt_is_working():
    facts = classify_codex_pane("thinking (12s • esc to interrupt)")
    assert facts.working_marker is True
    assert facts.resting_prompt is False


def test_approval_dialog_is_matched():
    text = (
        "Would you like to run the following command?\n"
        "  rm -rf build\n"
        "> Yes, just this once\n"
        "  No, and tell Codex what to do differently\n"
        "press enter to confirm or esc to cancel"
    )
    facts = classify_codex_pane(text)
    assert facts.approval_dialog is True
    assert facts.resting_prompt is False


def test_action_required_title_is_an_approval():
    for title in ("[ ! ] Action Required", "[ . ] Action Required"):
        facts = classify_codex_pane("some scrollback", pane_title=title)
        assert facts.approval_dialog is True, title


def test_trust_dialog_is_matched_and_not_an_approval():
    text = (
        "> You are in /Users/x/proj\n"
        "Do you trust the contents of this directory?"
    )
    facts = classify_codex_pane(text)
    assert facts.trust_dialog is True
    assert facts.approval_dialog is False
    assert facts.resting_prompt is False


def test_a_blank_capture_is_all_none_not_a_clear_screen():
    facts = classify_codex_pane("   \n  \n")
    assert facts.resting_prompt is None
    assert facts.approval_dialog is None
    assert facts.trust_dialog is None


def test_read_screen_with_no_markers_is_measured_false_not_none():
    facts = classify_codex_pane("just some ordinary command output\n$ ls")
    assert facts.resting_prompt is False
    assert facts.approval_dialog is False
    assert facts.trust_dialog is False


_MCP_APPROVAL_SCREEN = """\
• Calling carnivore.crosstalk_reply({"message_id":"m-1","text":"x"})

  Field 1/1
  Allow the carnivore MCP server to run tool "crosstalk_reply"?

  message_id: m-1
  text: x

  › 1. Allow                   Run the tool and continue
    2. Allow for this session  Run the tool and remember this choice for this session
    3. Always allow            Run the tool and remember this choice for future tool calls
    4. Cancel                  Cancel this tool call
  enter to submit | esc to cancel
"""


def test_mcp_tool_approval_is_an_approval_dialog():
    facts = classify_codex_pane(_MCP_APPROVAL_SCREEN)
    assert facts.approval_dialog is True
    assert facts.resting_prompt is False


def test_mcp_tool_approval_is_extracted_for_session_dialog_get():
    from src.core.approvals.extract import extract_dialog

    dialog = extract_dialog(_MCP_APPROVAL_SCREEN, "codex")
    assert dialog is not None and dialog.kind == "codex_approval"
    assert len(dialog.options) == 4


def test_a_bare_enter_to_submit_footer_is_not_an_approval():
    assert classify_codex_pane("some notes\nenter to submit | esc to cancel\n").approval_dialog is False


def test_mcp_approval_identity_survives_cursor_move_and_header_annotation():
    from src.core.approvals.extract import extract_dialog

    moved = (_MCP_APPROVAL_SCREEN.replace("Field 1/1", "Field 1/1 (1 required unanswered)")
             .replace("› 1.", "  1.").replace("  3. Always", "› 3. Always"))
    a, b = extract_dialog(_MCP_APPROVAL_SCREEN, "codex"), extract_dialog(moved, "codex")
    assert a.cursor != b.cursor
    assert a.fingerprint == b.fingerprint
    assert "required unanswered" not in b.question and "Field" not in b.question
    other = extract_dialog(_MCP_APPROVAL_SCREEN.replace("crosstalk_reply\"?", "crosstalk_send\"?"), "codex")
    assert other.fingerprint != a.fingerprint
    args = extract_dialog(_MCP_APPROVAL_SCREEN.replace("text: x", "text: y"), "codex")
    assert args.fingerprint != a.fingerprint
