
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from src.core.account_switch import copy_prompt
from src.core.approvals.auto_answer import account_copy, catalog, rules
from src.core.approvals.extract import extract_dialog
from src.core.session_startup_gate import GATE_AWAITING, startup_screen_kind
from src.core.session_titles.remote_control_reconnect import RECONNECTS
from tests.python.approvals.auto_helpers import FixedPolicy, make_engine
from tests.python.approvals.test_auto_answer_rules import Presses, reading, screen

EMAIL = "alice.smith@company.example.com"
COPY_ROW = f"Copy to {EMAIL} and continue"
FIRST, SECOND = "account_copy_belongs.txt", "account_copy_confirm.txt"
CONVERSATION = "0aaec5c6-61f5-4fab-bf51-96a88ca2e9bf"
ROWS_OURS = [SimpleNamespace(pid=9, ppid=1, command="zsh"), SimpleNamespace(pid=10, ppid=9, command=f"claude --resume {CONVERSATION} --remote-control=ZZ Switch 1")]


@pytest.fixture(autouse=True)
def _clean() -> Any:
    copy_prompt.clear()
    RECONNECTS.pending.clear()
    yield
    copy_prompt.clear()
    RECONNECTS.pending.clear()


def drive(screens: List[str], *, noted: bool = True, account: str = "work", knows: Optional[Dict[str, str]] = None, rows: Any = ROWS_OURS,
          pid: Optional[int] = 9, policy: Any = None, family: str = "claude", launch_running: Any = None, owner_differs: Any = None) -> Presses:
    presses = Presses()
    emails = {"work": EMAIL} if knows is None else knows
    if noted:
        copy_prompt.note_launch("t", account)

    async def info(_sid: str) -> Any:
        return SimpleNamespace(session=SimpleNamespace(id=_sid, working_dir="/p"), agent_family=family, startup_gate=GATE_AWAITING, tmux_session="t",
                               label="ZZ Switch 1")

    engine = make_engine(answer=presses, info=info, rows=lambda: rows, account_email=emails.get, policy=policy, launch_running=launch_running, owner_differs=owner_differs)

    async def go() -> None:
        for text in screens:
            task = engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(extract_dialog(text, "claude"), pid))
            if task is not None:
                await task

    asyncio.run(go())
    return presses


def test_both_screens_are_answered_for_a_matching_move_and_the_claude_ai_connect_is_queued() -> None:
    presses = drive([screen(FIRST), screen(SECOND)])
    assert presses.labels == [COPY_ROW, "Continue"]
    queued = RECONNECTS.pending["ses_1"]
    assert (queued.stage, queued.name) == ("connect", "ZZ Switch 1") and queued.old_bridge is None
    assert copy_prompt.claim("t", 9).stage == copy_prompt.STAGE_DONE


def test_the_screens_are_decoded_as_startup_dialogs_and_never_read_as_idle() -> None:
    for name in (FIRST, SECOND):
        dialog = extract_dialog(screen(name), "claude")
        assert dialog is not None and dialog.startup_kind == "account_copy"
        assert startup_screen_kind(screen(name)) == "account_copy"
    assert account_copy.is_belongs_dialog(extract_dialog(screen(FIRST), "claude")) and account_copy.is_confirm_dialog(extract_dialog(screen(SECOND), "claude"))
    assert rules.rule_for(extract_dialog(screen(FIRST), "claude")).info.id == catalog.RULE_ACCOUNT_COPY


@pytest.mark.parametrize("hint", ["Enter to confirm · Esc to exit", "enter to confirm · esc to exit"])
def test_both_spellings_of_claudes_hint_line_are_answered(hint: str) -> None:
    first = screen(FIRST).replace("enter to confirm · esc to exit", hint)
    assert drive([first, screen(SECOND)]).labels == [COPY_ROW, "Continue"]


def test_an_email_that_is_not_the_launched_accounts_presses_nothing() -> None:
    assert drive([screen(FIRST), screen(SECOND)], knows={"work": "someone.else@example.com"}).labels == []
    assert drive([screen(FIRST), screen(SECOND)], knows={}).labels == []
    other = screen(FIRST).replace("Logged in as  " + EMAIL, "Logged in as  other@example.com")
    assert drive([other]).labels == []


def test_a_launch_carnivore_did_not_move_presses_nothing() -> None:
    assert drive([screen(FIRST), screen(SECOND)], noted=False).labels == []
    assert drive([screen(FIRST)], pid=None).labels == []


def test_a_note_belongs_to_one_pane_and_expires() -> None:
    copy_prompt.note_launch("t", "work", now=0.0)
    assert copy_prompt.claim("t", 9, now=1.0) is not None
    assert copy_prompt.claim("t", 77, now=2.0) is None
    assert copy_prompt.claim("t", 9, now=copy_prompt.NOTE_SHORT_SECONDS + 5) is None


def test_screen_two_alone_or_after_the_owner_answered_screen_one_is_left_to_the_owner() -> None:
    assert drive([screen(SECOND)]).labels == []
    assert drive([screen(SECOND), screen(FIRST)]).labels == [COPY_ROW]
    copy_prompt.clear()
    copy_prompt.note_launch("t", "work")
    assert copy_prompt.claim("t", 9).stage == copy_prompt.STAGE_NEW


def test_each_screen_is_pressed_once_per_launch() -> None:
    assert drive([screen(FIRST), screen(FIRST), screen(SECOND), screen(SECOND)]).labels == [COPY_ROW, "Continue"]


def test_no_claude_under_the_pane_or_an_unreadable_process_table_presses_nothing() -> None:
    assert drive([screen(FIRST)], rows=[SimpleNamespace(pid=9, ppid=1, command="zsh")]).labels == []
    assert drive([screen(FIRST)], rows=None).labels == []


def test_another_family_and_the_rule_switched_off_press_nothing() -> None:
    assert drive([screen(FIRST)], family="codex").labels == []
    assert drive([screen(FIRST), screen(SECOND)], policy=FixedPolicy(off=[catalog.RULE_ACCOUNT_COPY])).labels == []


def test_a_launch_that_did_not_ask_for_remote_control_queues_no_connect() -> None:
    rows = [SimpleNamespace(pid=9, ppid=1, command="zsh"), SimpleNamespace(pid=10, ppid=9, command=f"claude --resume {CONVERSATION}")]
    assert drive([screen(FIRST), screen(SECOND)], rows=rows).labels == [COPY_ROW, "Continue"]
    assert "ses_1" not in RECONNECTS.pending


def test_every_other_startup_screen_is_untouched_by_the_rule() -> None:
    for name in ("trust_dialog.txt", "bypass_permissions_warning.txt", "dev_channels.txt", "mcp_server_approval.txt"):
        dialog = extract_dialog(screen(name), "claude")
        assert not account_copy.is_belongs_dialog(dialog) and not account_copy.is_confirm_dialog(dialog)
    wrong_rows = screen(FIRST).replace("Change login", "Change something")
    assert not account_copy.is_belongs_dialog(extract_dialog(wrong_rows, "claude"))
    swapped = screen(SECOND).replace("Continue\n", "Continue and share\n")
    assert not account_copy.is_confirm_dialog(extract_dialog(swapped, "claude"))


def test_nothing_is_typed_while_either_screen_is_up() -> None:
    from src.core.account_switch import continue_ready

    for name in (FIRST, SECOND):
        assert startup_screen_kind(screen(name)) is not None
        assert continue_ready.shows_empty_prompt(screen(name)) is False
