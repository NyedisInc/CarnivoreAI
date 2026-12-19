
from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Any, List, Optional

import pytest

from src.core.account_switch import continue_ready, copy_prompt
from src.core.approvals import answer, live_dialog
from src.core.approvals.answer import Choice
from src.core.approvals.dialog_gate import OPEN, dialog_verdict
from src.core.approvals.extract import extract_dialog
from src.core.session_delivery import input_box
from src.core.session_startup_gate import GATE_AWAITING, GATE_READY, resolve_startup_gate, startup_screen_kind
from src.core.session_titles import live_rename
from src.core.session_titles import remote_control_screen as rc_screen
from src.core.session_titles.remote_control_reconnect import RECONNECTS
from tests.python.approvals.auto_helpers import make_engine
from tests.python.approvals.test_auto_answer_rules import reading, screen
from tests.python.approvals.test_account_copy import COPY_ROW, EMAIL, ROWS_OURS

RAW1, RAW2 = "account_copy_belongs_raw_2_1_341.txt", "account_copy_confirm_raw_2_1_341.txt"
DOWN, UP, ENTER = "\x1b[B", "\x1b[A", "\r"
_GLYPH = re.compile(r"^(\s*)❯ (\S.*)$")
RULE = "─" * 132
PROMPT_BOX = [RULE, "❯ ", RULE, "  ⏵⏵ auto mode on (shift+tab to cycle)"]


@pytest.fixture(autouse=True)
def _clean() -> Any:
    copy_prompt.clear()
    RECONNECTS.pending.clear()
    yield
    copy_prompt.clear()
    RECONNECTS.pending.clear()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instant(_seconds: float) -> None:
        return None
    monkeypatch.setattr("src.core.approvals.answer.asyncio.sleep", instant)


class Pane:

    def __init__(self, text: str) -> None:
        lines = text.split("\n")
        self.lines, foot = live_dialog.join_wrapped_copy_row(lines, max(i for i, ln in enumerate(lines) if ln.strip().lower().startswith("enter to confirm")))
        end = foot
        while not self.lines[end - 1].strip():
            end -= 1
        start = end
        while self.lines[start - 1].strip():
            start -= 1
        self.rows = [i for i in range(start, end) if re.match(r"^\s*(❯ )?(Exit Claude Code|Change login|Copy to |Continue$|Go Back$)", self.lines[i])]
        self.cursor = next(n for n, i in enumerate(self.rows) if _GLYPH.match(self.lines[i]))
        self.labels = [self.lines[i].strip().lstrip("❯").strip() for i in self.rows]
        self.keys: List[str] = []
        self.pressed: Optional[str] = None

    async def capture(self) -> str:
        out = list(self.lines)
        for n, i in enumerate(self.rows):
            out[i] = f"  {'❯ ' if n == self.cursor else '  '}{self.labels[n]}"
        return "\n".join(out)

    async def send(self, key: str) -> None:
        self.keys.append(key)
        if key == DOWN:
            self.cursor = min(len(self.rows) - 1, self.cursor + 1)
        elif key == UP:
            self.cursor = max(0, self.cursor - 1)
        elif key == ENTER:
            self.pressed = self.labels[self.cursor]


def third_row_selected(text: str) -> str:
    return text.replace("  ❯ Exit Claude Code\n", "    Exit Claude Code\n").replace("    Copy to ", "  ❯ Copy to ", 1)


def press_through_driver(panes: List[Pane], *, noted: bool = True, emails: Any = None) -> List[Optional[str]]:
    if noted:
        copy_prompt.note_launch("t", "work")
    current: List[Pane] = []

    async def answer_seam(session_id: str, fingerprint: str, label: str, options: Any = None) -> None:
        pane = current[0]
        await answer.answer_dialog(family="claude", fingerprint=fingerprint, choice=Choice(option=label), capture=pane.capture, send=pane.send)

    async def info(_sid: str) -> Any:
        return SimpleNamespace(session=SimpleNamespace(id=_sid, working_dir="/p"), agent_family="claude", startup_gate=GATE_AWAITING, tmux_session="t",
                               label="ZZ Account Screens Two")

    engine = make_engine(answer=answer_seam, info=info, rows=lambda: ROWS_OURS, account_email=({"work": EMAIL} if emails is None else emails).get)

    async def go() -> None:
        for pane in panes:
            current[:] = [pane]
            task = engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(extract_dialog(await pane.capture(), "claude"), 9))
            if task is not None:
                await task

    asyncio.run(go())
    return [p.pressed for p in panes]


def test_the_raw_screens_decode_and_the_driver_presses_each_intended_row() -> None:
    one, two = Pane(screen(RAW1)), Pane(screen(RAW2))
    assert press_through_driver([one, two]) == [COPY_ROW, "Continue"]
    assert one.keys == [DOWN, DOWN, ENTER] and two.keys == [UP, ENTER]
    assert RECONNECTS.pending["ses_1"].name == "ZZ Account Screens Two"


def test_screen_one_with_the_third_row_already_selected_is_one_enter() -> None:
    one = Pane(third_row_selected(screen(RAW1)))
    assert extract_dialog(asyncio.run(one.capture()), "claude").cursor == 2
    assert press_through_driver([one]) == [COPY_ROW] and one.keys == [ENTER]


@pytest.mark.parametrize("name", [RAW1, RAW2])
def test_a_raw_screen_is_waiting_on_the_owner_and_never_an_idle_prompt(name: str) -> None:
    text = screen(name)
    assert startup_screen_kind(text) == "account_copy"
    assert resolve_startup_gate(pane_alive=True, first_hook_at=None, instance_age_seconds=600.0, tail=text) == GATE_AWAITING
    assert continue_ready.shows_empty_prompt(text) is False
    assert input_box.box_text(text) not in ("", None)
    assert live_rename.prompt_box_state(text) != live_rename.BOX_EMPTY
    assert rc_screen.classify_menu(text) == rc_screen.MENU_NONE and not rc_screen.dialog_on_screen(text)
    info = SimpleNamespace(activity_status="idle", agent_family="claude", startup_gate=GATE_READY, tmux_session="t", custom_profile=None)
    manager = SimpleNamespace(get_session_info=lambda session_id: _async(info))

    async def capture(_name: str) -> str:
        return text

    assert asyncio.run(dialog_verdict(SimpleNamespace(session_manager=manager), "ses_1", capture=capture)) == OPEN


async def _async(value: Any) -> Any:
    return value


def test_a_mismatching_email_on_the_raw_screens_presses_nothing() -> None:
    assert press_through_driver([Pane(screen(RAW1)), Pane(screen(RAW2))], emails={"work": "other@example.com"}) == [None, None]
    assert press_through_driver([Pane(screen(RAW1))], emails={}) == [None]


QUOTE_BOTH = "\n".join([
    "⏺ Here are the two screens from the issue:",
    "", RULE, "  This session belongs to another account", "", "  Started as    another account", "  Logged in as  old.person@example.com", "",
    "  ❯ Exit Claude Code", "    Change login", "    Copy to old.person@example.com and continue", "", "", "  enter to confirm · esc to exit", "",
    RULE, "  Copy this session to old.person@example.com?", "", "  Continuing this conversation in a new account shares its history.", "",
    "    Continue", "  ❯ Go Back", "", "", "  enter to confirm · esc to cancel", "",
])


def with_history(dialog_text: str) -> str:
    return QUOTE_BOTH + "\n" + dialog_text


def test_a_history_that_quotes_both_screens_does_not_move_the_live_dialog() -> None:
    live1, live2 = with_history(screen(RAW1)), with_history(screen(RAW2))
    assert extract_dialog(live1, "claude").question == "This session belongs to another account"
    assert EMAIL in extract_dialog(live2, "claude").question and "old.person" not in extract_dialog(live2, "claude").question
    assert press_through_driver([Pane(live1), Pane(live2)]) == [COPY_ROW, "Continue"]


def test_a_quoted_dialog_above_an_ordinary_prompt_is_never_pressed() -> None:
    idle = QUOTE_BOTH + "\n" + "\n".join(["⏺ ok", ""] + PROMPT_BOX)
    assert extract_dialog(idle, "claude") is None
    quote_only_screen2 = "\n".join(["⏺ I saw this:", "", RULE, "  Copy this session to " + EMAIL + "?", "", "    Continue", "  ❯ Go Back", "", "", "  enter to confirm · esc to cancel", "", *PROMPT_BOX])
    assert extract_dialog(quote_only_screen2, "claude") is None


def test_an_account_record_without_an_email_or_with_a_stale_one_presses_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path
    from src.core.account_switch import launch_env, session_pin
    from src.config.provider_accounts import ProviderAccount

    monkeypatch.setattr(launch_env, "_config_path", lambda: Path("/nonexistent/config.json"))
    monkeypatch.setattr(session_pin, "all_accounts", lambda _p: [ProviderAccount(id="work", name="work", provider="claude", claude_config_dir="/profiles/work")])
    assert copy_prompt.email_of_account("work", read=lambda _dir: None) is None
    assert copy_prompt.email_of_account("gone", read=lambda _dir: EMAIL) is None
    assert press_through_driver([Pane(screen(RAW1))], emails={"work": copy_prompt.email_of_account("work", read=lambda _d: None)}) == [None]
    assert press_through_driver([Pane(screen(RAW1))], emails={"work": "stale.old@example.com"}) == [None]
