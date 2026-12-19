
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from src.core.account_switch import continue_ready, copy_prompt
from src.core.approvals.auto_answer import account_copy, engine as engine_mod
from src.core.approvals.dialog_gate import OPEN, dialog_verdict
from src.core.approvals.extract import extract_dialog
from src.core.attention.evidence import STATE_BUSY, STATE_DONE_IDLE, STATE_UNKNOWN
from src.core.session_startup_gate import GATE_AWAITING, startup_screen_kind
from tests.python.approvals.auto_helpers import make_engine
from tests.python.approvals.test_account_copy import COPY_ROW, EMAIL, ROWS_OURS, drive
from tests.python.approvals.test_account_copy_review import WORK, _app, _capture
from tests.python.approvals.test_auto_answer_rules import Presses, reading, screen

FULL1, FULL2 = "account_copy_belongs_fullscreen.txt", "account_copy_confirm_fullscreen.txt"


@pytest.fixture(autouse=True)
def _clean() -> Any:
    copy_prompt.clear()
    yield
    copy_prompt.clear()


@pytest.mark.parametrize("name", [FULL1, FULL2])
def test_the_full_screen_drawing_is_recognized_and_held(name: str) -> None:
    text = screen(name)
    assert startup_screen_kind(text) == "account_copy"
    assert asyncio.run(dialog_verdict(_app(), "s", capture=_capture(text))) == OPEN
    assert continue_ready.shows_empty_prompt(text) is False
    dialog = extract_dialog(text, "claude")
    assert dialog is not None and (account_copy.is_belongs_dialog(dialog) or account_copy.is_confirm_dialog(dialog))


def test_the_full_screen_drawing_is_answered_when_the_note_is_valid() -> None:
    assert drive([screen(FULL1), screen(FULL2)]).labels == [COPY_ROW, "Continue"]
    assert drive([screen(FULL1)], noted=False).labels == []


def _quiet(state: str) -> Any:
    return SimpleNamespace(stale=False, verdict=SimpleNamespace(state=state), evidence=SimpleNamespace(dialog=None, identity=("s", "t", 1, 9)))


def test_one_early_idle_or_busy_reading_does_not_drop_the_note() -> None:
    copy_prompt.note_launch("t", WORK)
    engine = make_engine(answer=Presses(), rows=lambda: ROWS_OURS, account_email={WORK: EMAIL}.get)
    target = SimpleNamespace(session_id="ses_1")
    engine.on_observation(target, _quiet(STATE_BUSY))
    assert copy_prompt.has_note("t")
    engine.on_observation(target, _quiet(STATE_UNKNOWN))
    engine.on_observation(target, _quiet(STATE_DONE_IDLE))
    assert copy_prompt.has_note("t")
    engine.on_observation(target, _quiet(STATE_DONE_IDLE))
    assert copy_prompt.has_note("t") is False


def test_one_early_running_record_at_press_time_waits_and_a_second_declines() -> None:
    FIXTURE = "account_copy_belongs_raw_2_1_341.txt"
    copy_prompt.note_launch("t", WORK)
    seq = iter([True, False])
    presses = drive([screen(FIXTURE)] * 2, noted=False, launch_running=lambda _t: next(seq))
    assert presses.labels == [COPY_ROW]
    copy_prompt.clear()
    copy_prompt.note_launch("t", WORK)
    presses = drive([screen(FIXTURE)] * 3, noted=False, launch_running=lambda _t: True)
    assert presses.labels == [] and copy_prompt.has_note("t") is False


def test_a_swarm_wake_is_not_told_the_engine_will_answer_once_the_rule_declined_for_good() -> None:
    dialog = extract_dialog(screen("account_copy_belongs_raw_2_1_341.txt"), "claude")
    info = SimpleNamespace(agent_family="claude", tmux_session="t", session=SimpleNamespace(id="ses_1", working_dir="/p"), startup_gate=GATE_AWAITING)
    assert drive([screen("account_copy_belongs_raw_2_1_341.txt")], knows={WORK: "someone.else@example.com"}).labels == []
    assert asyncio.run(engine_mod.will_answer(dialog, info)) is False
    copy_prompt.clear()
    copy_prompt.note_launch("t", WORK)
    assert asyncio.run(engine_mod.will_answer(dialog, info)) is True
