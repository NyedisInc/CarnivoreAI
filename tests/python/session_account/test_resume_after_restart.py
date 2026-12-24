from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from src.core.sessions import guarded_paste
from src.core.sessions.guarded_paste import PasteRefused

from src.core.account_switch import resume_after_restart as rar
from src.core.session_startup_gate import GATE_READY


def _info(name: str, status: str = "idle", gate: str = GATE_READY) -> SimpleNamespace:
    return SimpleNamespace(tmux_session=name, startup_gate=gate, activity_status=status,
                           session=SimpleNamespace(id=f"ses_{name}"))


class _Ops:

    def __init__(self) -> None:
        self.reads = 0

    async def list(self):
        self.reads += 1
        first = self.reads == 1
        return [_info("other"), _info("carnivore_x", status="unknown", gate="awaiting_startup_prompt" if first else GATE_READY)]

    async def durable_keys(self, infos):
        return {}


@pytest.fixture
def wired(monkeypatch):
    ops = _Ops()
    sent: list = []
    refusals = [PasteRefused("pane_dialog_open", "busy")]

    async def paste(app_state, session_id, text, options):
        if refusals:
            raise refusals.pop()
        sent.append((session_id, text, options.fresh_dialog_check))

    monkeypatch.setattr(rar.bring_up, "ops_for_app", lambda _state: ops)
    monkeypatch.setattr(guarded_paste, "paste_through_gates", paste)
    return sent


def test_waits_past_the_startup_screens_then_types_resume_once_with_a_fresh_screen_check(wired):
    assert asyncio.run(rar.resume_when_ready(object(), "carnivore_x", settle=0, retry=0, step=0)) is True
    assert wired == [("ses_carnivore_x", "continue", True)]


def test_schedules_continue_with_no_beast_mode_check(monkeypatch):
    scheduled: list = []
    monkeypatch.setattr(rar, "schedule_text", lambda state, name, text: scheduled.append((name, text)))
    assert rar.schedule(object(), "carnivore_x") is True
    assert scheduled == [("carnivore_x", "continue")]


def test_a_resume_that_gives_up_tells_the_owner_instead_of_only_logging(monkeypatch):
    told: list = []
    monkeypatch.setattr(rar.frames, "resume_failed", lambda session: told.append(("failed", session)))
    monkeypatch.setattr(rar.bring_up, "ops_for_app", lambda _state: _Ops())

    async def refuse(app_state, session_id, text, options):
        raise PasteRefused("input_box_busy", "words in the box")

    monkeypatch.setattr(guarded_paste, "paste_through_gates", refuse)
    assert asyncio.run(rar.resume_when_ready(object(), "carnivore_x", settle=0, retry=0, step=0)) is False
    assert told == [("failed", "carnivore_x")]


def test_a_resume_that_goes_in_tells_nobody(wired, monkeypatch):
    told: list = []
    monkeypatch.setattr(rar.frames, "limit_rotation", lambda outcome, **kw: told.append(outcome))
    assert asyncio.run(rar.resume_when_ready(object(), "carnivore_x", settle=0, retry=0, step=0)) is True
    assert told == []
