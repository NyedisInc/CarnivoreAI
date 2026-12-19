
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.core.approvals.extract import ROLE_OPTION, ROLE_OTHER, extract_dialog
from src.core.attention.evidence import FAMILY_CLAUDE, Evidence
from src.core.attention.pane_markers import classify_pane_tail
from src.core.attention.registry_record import REG_WAITING
from src.core.attention.resolve import WAITING_INPUT_NEEDED, resolve_attention
from src.core.attention.transcript_facts import FACTS_NO_RECORD, TranscriptFacts
from src.core.session_status import LIVENESS_LIVE
from tests.attention.test_ask_toast_withdraw import WORKING_SCREEN, harness, open_ids, tick, waiting  # noqa: F401
from tests.test_attention_resolve import _registry
from tests.test_attention_wiring import busy_pair, gathered_file_tiers, no_real_pulls  # noqa: F401

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "approvals"
WIDTHS = (52, 60, 80, 120)
NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


def _screen(width: int) -> str:
    return (FIXTURES / f"claude_ask_2_1_341_{width}.txt").read_text()


@pytest.mark.parametrize("width", WIDTHS)
def test_the_pane_classifies_as_a_question_dialog(width: int) -> None:
    assert classify_pane_tail(_screen(width).splitlines()).question_dialog is True


@pytest.mark.parametrize("width", WIDTHS)
def test_the_extractor_reads_question_rows_and_cursor(width: int) -> None:
    dialog = extract_dialog(_screen(width), FAMILY_CLAUDE)
    assert dialog is not None and dialog.kind == "ask_user_question"
    assert "Which color do you pick?" in dialog.question
    assert [(r.label, r.role) for r in dialog.rows] == [
        ("Red", ROLE_OPTION), ("Blue", ROLE_OPTION), ("Type something else", ROLE_OTHER)]
    assert dialog.cursor == 0 and dialog.options == ("Red", "Blue")


@pytest.mark.parametrize("width", WIDTHS)
def test_registry_waiting_with_the_new_screen_is_the_question_status(width: int) -> None:
    text = _screen(width)
    pane = classify_pane_tail(text.splitlines())
    verdict = resolve_attention(Evidence(
        tmux_liveness=LIVENESS_LIVE, agent_family=FAMILY_CLAUDE,
        registry=_registry(REG_WAITING, waiting_for=WAITING_INPUT_NEEDED),
        transcript=TranscriptFacts(verdict=FACTS_NO_RECORD), pane=pane, now=NOW,
        dialog=extract_dialog(text, FAMILY_CLAUDE) if pane.shows_dialog else None))
    assert (verdict.state, verdict.reason) == ("needs_user", "question")


@pytest.mark.parametrize("hint", [
    "↑/↓ to navigate · enter to select · esc to close",
    "↑/↓ to navigate · enter to select",
    "enter to select · esc to cancel and more words here",
])
def test_other_menus_with_similar_hints_are_not_a_question_dialog(hint: str) -> None:
    text = "\n".join(["  Some menu", "", "  ❯ 1. One", "    2. Two", "", f"  {hint}"])
    assert classify_pane_tail(text.splitlines()).question_dialog is not True


def test_the_short_footer_alone_needs_its_second_sign() -> None:
    text = "\n".join(["  Pick a model", "", "  Opus", "  Sonnet", "", "  enter to select · esc to cancel"])
    assert classify_pane_tail(text.splitlines()).question_dialog is not True
    assert extract_dialog(text, FAMILY_CLAUDE) is None


@pytest.mark.parametrize("width", WIDTHS)
def test_the_guarded_paste_dialog_read_says_open(width: int) -> None:
    import asyncio
    from types import SimpleNamespace
    from src.core.approvals.dialog_gate import OPEN, dialog_verdict
    from src.core.session_startup_gate import GATE_READY

    info = SimpleNamespace(activity_status="unknown", agent_family=FAMILY_CLAUDE, startup_gate=GATE_READY,
                           tmux_session="cloude_x-1", custom_profile=None)

    async def get_session_info(session_id: str) -> SimpleNamespace:
        return info

    async def capture(_tmux_name: str) -> str:
        return _screen(width)

    state = SimpleNamespace(session_manager=SimpleNamespace(get_session_info=get_session_info))
    assert asyncio.run(dialog_verdict(state, "ses_1", capture=capture)) == OPEN


def _live(name: str) -> str:
    return (FIXTURES / f"claude_2_1_341_{name}.txt").read_text()


@pytest.mark.parametrize("name", ["multi-q1", "multi-q2-select", "multi-q2-checked", "multi-review", "multi-submit",
                                  "single-100", "free-cursor", "free-typing", "free-typed"])
def test_every_live_ask_shape_is_a_question_dialog(name: str) -> None:
    text = _live(name)
    assert classify_pane_tail(text.splitlines()).question_dialog is True
    assert extract_dialog(text, FAMILY_CLAUDE) is not None


def test_the_multi_question_tab_strip_and_position_are_read() -> None:
    first = extract_dialog(_live("multi-q1"), FAMILY_CLAUDE)
    assert [(t.title, t.answered) for t in first.tabs] == [("Fruit", False), ("Toppings", False)]
    assert first.question_index == 1
    second = extract_dialog(_live("multi-q2-select"), FAMILY_CLAUDE)
    assert [(t.title, t.answered) for t in second.tabs] == [("Fruit", True), ("Toppings", False)]
    assert second.question_index == 2
    ticked = extract_dialog(_live("multi-q2-checked"), FAMILY_CLAUDE)
    assert ticked.question_index == 2


def test_multi_select_rows_carry_their_ticks_and_the_next_row() -> None:
    d = extract_dialog(_live("multi-q2-checked"), FAMILY_CLAUDE)
    assert d.multi_select
    assert [(r.label, r.role, r.checked) for r in d.rows] == [
        ("Cream", "option", True), ("Nuts", "option", True), ("Honey", "option", False),
        ("Type something else", "other", False), ("Next", "submit", None)]
    assert d.cursor == 1


def test_the_free_text_row_is_the_cursor_row() -> None:
    for name in ("free-cursor", "free-typing"):
        d = extract_dialog(_live(name), FAMILY_CLAUDE)
        assert d.cursor == 2 and d.rows[2].role == ROLE_OTHER


def test_the_permission_prompt_with_the_amend_hint_first_is_decoded() -> None:
    text = _live("perm-write")
    assert classify_pane_tail(text.splitlines()).permission_dialog is True
    d = extract_dialog(text, FAMILY_CLAUDE)
    assert d is not None and d.kind == "permission" and d.question == "Do you want to create asktest-perm.txt?"
    assert d.options[0] == "Yes" and d.options[-1] == "No" and d.cursor == 0


@pytest.mark.parametrize("name", ["multi-q1", "single-100", "multi-q2-checked"])
def test_the_alert_raises_once(name: str) -> None:
    text = _live(name)
    pane = classify_pane_tail(text.splitlines())
    evidence = Evidence(
        tmux_liveness=LIVENESS_LIVE, agent_family=FAMILY_CLAUDE,
        registry=_registry(REG_WAITING, waiting_for=WAITING_INPUT_NEEDED),
        transcript=TranscriptFacts(verdict=FACTS_NO_RECORD), pane=pane, now=NOW,
        dialog=extract_dialog(text, FAMILY_CLAUDE))
    first, second = resolve_attention(evidence), resolve_attention(evidence)
    assert (first.state, first.reason) == ("needs_user", "question")
    assert (first.state, first.reason, first.activity_hint) == (second.state, second.reason, second.activity_hint)


@pytest.mark.parametrize("name", ["multi-q1", "single-100", "multi-q2-checked"])
def test_the_watcher_raises_one_open_alert_for_the_live_screen(harness, name: str) -> None:
    tick(harness, busy_pair(), WORKING_SCREEN)
    for _ in range(4):
        tick(harness, waiting("input needed"), _live(name))
    asks = [t for t in harness["manager"].toasts if t.kind in ("PermissionRequest", "Notification")]
    assert len(asks) == 1 and open_ids(harness) == [asks[0].id]
    assert harness["watcher"].observation_for("ses_a").verdict.reason == "question"
