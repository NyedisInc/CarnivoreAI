
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

from src.core.approvals.dev_channels import carnivore_answers, is_dev_channels_dialog
from src.core.approvals.extract import DEV_CHANNELS_ACCEPT, extract_dialog
from src.core.approvals.auto_answer import catalog
from src.core.session_startup_gate import startup_screen_kind
from tests.python.approvals.test_auto_answer_rules import AWAITING, PROJECT, reading, run, screen

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "startup_screens"
_HINT_LINE = re.compile(r"^\s*(?:Enter to confirm|Space to select|Ctrl\+A to show|to rename|Esc to)", re.I)
HINTED = sorted(p.name for p in FIXTURES.glob("*.txt") if any(_HINT_LINE.match(ln) for ln in p.read_text().splitlines()))
UNDECODED = ("resume_picker.txt",)
DECODED = [n for n in HINTED if n not in UNDECODED and not n.startswith(("held-always-", "held-clipped-"))]


def lowered(name: str) -> str:
    return "\n".join(ln.lower() if _HINT_LINE.match(ln) else ln for ln in screen(name).splitlines()) + "\n"


def test_the_2_1_341_dev_channels_screen_is_decoded_and_pressed() -> None:
    text = screen("dev_channels_2_1_341.txt")
    dialog = extract_dialog(text, "claude")
    assert is_dev_channels_dialog(dialog) and carnivore_answers(dialog)
    assert run(text).labels == [DEV_CHANNELS_ACCEPT]


def test_the_foreign_channel_is_still_refused_under_a_lowercase_footer() -> None:
    text = lowered("dev_channels_foreign.txt")
    assert not carnivore_answers(extract_dialog(text, "claude"))
    assert run(text).labels == []


@pytest.mark.parametrize("name", DECODED)
def test_lowercase_footer_decodes_to_the_same_dialog(name: str) -> None:
    before, after = extract_dialog(screen(name), "claude"), extract_dialog(lowered(name), "claude")
    assert before is not None and after is not None
    assert (after.kind, after.question, after.options, after.fingerprint, after.startup_kind) == (
        before.kind, before.question, before.options, before.fingerprint, before.startup_kind)


@pytest.mark.parametrize("name", HINTED)
def test_lowercase_footer_keeps_the_startup_gate_kind(name: str) -> None:
    assert startup_screen_kind(lowered(name)) == startup_screen_kind(screen(name))


@pytest.mark.parametrize("name, rule", [("trust_dialog.txt", catalog.RULE_FOLDER_TRUST), ("external_imports.txt", catalog.RULE_EXTERNAL_IMPORTS),
                                        ("dev_channels.txt", catalog.RULE_DEV_CHANNELS)])
def test_auto_answer_presses_the_same_label_under_a_lowercase_footer(name: str, rule: str) -> None:
    text = screen(name, PROJECT) if name == "trust_dialog.txt" else screen(name)
    low = "\n".join(ln.lower() if _HINT_LINE.match(ln) else ln for ln in text.splitlines()) + "\n"
    assert run(low).labels == run(text).labels != []


def test_a_title_with_no_footer_is_still_no_dialog() -> None:
    text = "\n".join(ln for ln in screen("dev_channels_2_1_341.txt").splitlines() if "enter to confirm" not in ln)
    assert extract_dialog(text, "claude") is None


def test_a_lowercase_hint_in_prose_is_not_a_footer() -> None:
    text = screen("dev_channels_2_1_341.txt").replace("  enter to confirm · esc to cancel", "  press enter to confirm · esc to cancel, then wait")
    assert extract_dialog(text, "claude") is None


def test_lowercase_permission_and_ask_footers_are_read() -> None:
    perm = "Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n esc to cancel · tab to amend\n"
    assert extract_dialog(perm, "claude") is not None
    from src.core.attention.pane_markers import classify_pane_tail
    ask = ["Which?", " ❯ 1. Red", "   2. Blue", "", " enter to select · ↑/↓ to navigate · esc to cancel"]
    assert classify_pane_tail(ask).question_dialog is True


def test_the_light_goes_yellow_for_the_2_1_341_screen_even_without_a_decoded_dialog() -> None:
    from datetime import datetime, timezone
    from src.core.attention.startup_screen import classify_startup_screen, gate_with_screen, StartupScreen
    text = screen("dev_channels_2_1_341.txt")
    found = classify_startup_screen(text, registry_present=False, record_absent=True, agent_alive=True, resting=False)
    assert found == ("dev_channels", True)
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    obs = SimpleNamespace(stale=False, evidence=SimpleNamespace(now=now, startup_screen=StartupScreen("dev_channels", text, now, True)))
    assert gate_with_screen("ready", obs) == AWAITING
