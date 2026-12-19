
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.approvals.auto_answer import rules as auto_rules
from src.core.approvals.auto_answer.catalog import RULE_INFOS
from src.core.approvals.extract import extract_dialog
from src.core.approvals.inbox import DialogProvider
from src.core.attention.evidence import FAMILY_CLAUDE, Evidence
from src.core.attention.login_screen import detect_login_code_screen
from src.core.attention.pane_markers import classify_pane_tail
from src.core.attention.registry_record import REG_WAITING
from src.core.attention.resolve import WAITING_INPUT_NEEDED, resolve_attention
from src.core.attention.transcript_facts import FACTS_NO_RECORD, TranscriptFacts
from src.core.screens import catalog as C
from src.core.screens.skeleton import skeleton_of
from src.core.screens.triggers import triggers_for
from src.core.session_status import LIVENESS_LIVE
from tests.test_attention_resolve import _registry

FIXTURE = Path(__file__).parent / "fixtures" / "login_code.txt"
NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
FAKE_CODE = "FAKECODE-1234567890-abcdefghij"
RESTING_TAIL = ["", "────────────────", "❯ ", "────────────────", "  ⏵⏵ bypass permissions on"]
QUOTED_PAGE = ["Login", "Browser didn't open? Use the URL below to sign in (c to copy)", "https://example.invalid/a",
               "Paste code here if prompted", ">", "esc to cancel"]


def page() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def evidence_for(text: str, *, waiting: bool = True) -> Evidence:
    pane = classify_pane_tail(text.splitlines())
    return Evidence(tmux_liveness=LIVENESS_LIVE, agent_family=FAMILY_CLAUDE,
                    registry=_registry(REG_WAITING, waiting_for=WAITING_INPUT_NEEDED) if waiting else _registry("idle"),
                    transcript=TranscriptFacts(verdict=FACTS_NO_RECORD), pane=pane, now=NOW,
                    dialog=extract_dialog(text, FAMILY_CLAUDE) if pane.shows_dialog else None)


def test_the_page_is_recognized_and_is_not_a_resting_prompt() -> None:
    verdict = classify_pane_tail(page().splitlines())
    assert verdict.login_code is True and verdict.shows_dialog and not verdict.shows_no_dialog
    assert verdict.resting_prompt is False


def test_a_wrapped_url_that_scrolled_the_title_out_still_matches() -> None:
    wrapped = ["Browser didn't open? Use the URL below to sign in (c to copy)"] + ["https://example.invalid/%d" % i for i in range(30)]
    assert classify_pane_tail(wrapped + ["", "Paste code here if prompted", ">", "esc to cancel"]).login_code is True
    assert classify_pane_tail(["Paste code here if prompted", ">", "esc to cancel"]).login_code is True


def test_a_typed_code_in_the_box_and_a_footerless_page_with_the_browser_line_match() -> None:
    assert detect_login_code_screen(QUOTED_PAGE[:4] + [">"]) is True
    assert detect_login_code_screen(["Paste code here if prompted", "> " + FAKE_CODE, "esc to cancel"]) is True


@pytest.mark.parametrize("tail", [RESTING_TAIL, ["✻ Thinking… (3s · esc to interrupt)"], ["done", "❯ please look at this"]])
def test_a_conversation_quoting_the_page_does_not_match(tail: list) -> None:
    assert classify_pane_tail(["Claude said:"] + ["  " + line for line in QUOTED_PAGE] + tail).login_code is False


@pytest.mark.parametrize("lines", [
    ["Paste code here if prompted"],
    ["Paste code here if prompted", ">"],
    ["Browser didn't open? Use the URL below to sign in", "https://example.invalid/a"],
    ["see: Paste code here if prompted today", ">", "esc to cancel"],
    ["Paste code here if prompted", ">", "esc to cancel", "extra"],
])
def test_partial_pages_do_not_match(lines: list) -> None:
    assert detect_login_code_screen(lines) is False


def test_the_light_is_waiting_on_the_owner_not_unknown() -> None:
    verdict = resolve_attention(evidence_for(page()))
    assert (verdict.state, verdict.reason) == ("needs_user", "question")


def test_the_light_is_waiting_even_when_the_url_is_the_real_oauth_path() -> None:
    text = page().replace("https://example.invalid/login/authorize", "https://claude.com/cai/oauth/authorize")
    assert classify_pane_tail(text.splitlines()).login_code is True
    assert resolve_attention(evidence_for(text)).state == "needs_user"


def test_no_screen_is_filed_and_no_dialog_is_decoded() -> None:
    assert extract_dialog(page(), FAMILY_CLAUDE) is None
    assert triggers_for(evidence_for(page())) == ()


def test_nothing_may_press_or_answer_the_page() -> None:
    assert auto_rules.rule_for(extract_dialog(page(), FAMILY_CLAUDE)) is None
    assert C.SCREEN_LOGIN_CODE not in {info.screen for info in RULE_INFOS}
    assert all(C.SCREEN_LOGIN_CODE not in (rule.info.screen,) for rule in auto_rules.RULES)


def _open_cards(ev: Evidence) -> list:
    verdict = resolve_attention(ev)
    observation = SimpleNamespace(stale=False, evidence=ev, verdict=verdict)
    watcher = SimpleNamespace(observed_session_ids=lambda: ["ses_1"], observation_for=lambda _sid: observation)
    return DialogProvider(lambda: watcher, lambda: None)._open()


def test_the_approvals_inbox_files_no_card_for_the_page() -> None:
    assert _open_cards(evidence_for(page())) == []


def test_a_pasted_code_and_the_url_never_reach_a_filed_skeleton() -> None:
    text = page().replace("\n >\n", "\n > %s\n" % FAKE_CODE)
    skeleton = skeleton_of(text)
    assert FAKE_CODE not in skeleton and "example.invalid" not in skeleton and "<url>" in skeleton


def test_the_catalog_lists_the_page_as_a_claude_light_screen() -> None:
    screen = next(s for s in C.all_screens() if s.id == C.SCREEN_LOGIN_CODE)
    assert screen.family == C.FAMILY_CLAUDE and screen.feeds == (C.FEED_LIGHT,)


PERM_ABOVE = (Path(__file__).resolve().parents[2] / "fixtures" / "approvals" / "claude_permission.txt").read_text().splitlines() + ["", ""]
LOGIN_ROWS = ["", " Login", "", " Browser didn't open? Use the URL below to sign in (c to copy)", "",
              " https://example.invalid/authorize?code=true&client_id=x", " &state=FAKESTATE0123456789", "",
              " Paste code here if prompted"]


def test_a_pasted_code_that_wraps_over_several_rows_still_matches() -> None:
    from src.core.attention.login_screen import MAX_CODE_ROWS
    rows = [" > " + FAKE_CODE] + ["   " + FAKE_CODE] * (MAX_CODE_ROWS - 1)
    assert classify_pane_tail(LOGIN_ROWS + rows + [" esc to cancel"]).login_code is True
    assert classify_pane_tail(LOGIN_ROWS + rows + ["   " + FAKE_CODE, " esc to cancel"]).login_code is False


def test_wrapped_code_rows_never_let_a_quote_through() -> None:
    quote = ["Claude said:"] + ["  " + line for line in QUOTED_PAGE[:4] + [">", "tail9876"]]
    assert classify_pane_tail(quote + RESTING_TAIL).login_code is False
    assert detect_login_code_screen(["Paste code here if prompted", ">", "  ❯", "esc to cancel"]) is False


@pytest.mark.parametrize("above", [PERM_ABOVE, ["Which db?", "❯ 1. pg", "  2. mysql", "Enter to select · ↑/↓ to navigate · Esc to cancel", ""]])
def test_an_older_dialog_above_the_page_makes_no_card_and_no_answer(above: list) -> None:
    text = "\n".join(above + LOGIN_ROWS + [" > ", " esc to cancel"])
    assert classify_pane_tail(text.splitlines()).login_code is True
    assert extract_dialog(text, FAMILY_CLAUDE) is None
    assert auto_rules.rule_for(extract_dialog(text, FAMILY_CLAUDE)) is None
    assert _open_cards(evidence_for(text)) == []
    assert extract_dialog("\n".join(above), FAMILY_CLAUDE) is not None


def test_the_skeleton_masks_a_wrapped_url_and_the_rows_of_a_wrapped_code() -> None:
    text = "\n".join(LOGIN_ROWS + [" > CODEPARTONE0123456789abcdef", "   CODEPARTTWO0123456789abcdef", "   tail9876", " esc to cancel"])
    skeleton = skeleton_of(text)
    for leaked in ("FAKESTATE", "CODEPART", "tail9876", "example.invalid"):
        assert leaked not in skeleton, skeleton
    assert "Paste code here if prompted" in skeleton and "esc to cancel" in skeleton


def test_the_pre_paste_gate_refuses_while_the_page_is_up_even_if_the_light_is_not_question_yet() -> None:
    import asyncio
    from src.core.approvals.dialog_gate import CLEAR, OPEN, dialog_verdict
    from src.core.session_startup_gate import GATE_READY

    info = SimpleNamespace(activity_status="idle", agent_family="claude", startup_gate=GATE_READY, tmux_session="cloude_x")
    manager = SimpleNamespace(get_session_info=lambda session_id: _async(info))
    state = SimpleNamespace(session_manager=manager)

    async def capture(_name: str) -> str:
        return "\n".join(["some earlier text"] + LOGIN_ROWS + [" > ", " esc to cancel"])

    async def quiet(_name: str) -> str:
        return "just a reply\n\n❯ "

    assert asyncio.run(dialog_verdict(state, "ses_1", capture=capture)) == OPEN
    assert asyncio.run(dialog_verdict(state, "ses_1", capture=quiet)) == CLEAR


async def _async(value):
    return value
