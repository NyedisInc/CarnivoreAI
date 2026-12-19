from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.core.account_switch import auto_restart as ar
from src.core.account_switch import resume_after_restart as rar
from src.core.session_startup_gate import GATE_READY
from src.core.sessions import guarded_paste
from src.core.sessions.guarded_paste import PasteRefused

MAY_BE_IN_THE_BOX = ["returned_to_box", "delivery_uncertain", "paste_not_submitted", "session_paste_failed"]
NOTHING_PASTED = ["input_box_busy", "pane_dialog_open", "paste_not_settled", "input_box_unread"]


class _Rotation:

    def __init__(self, code: str) -> None:
        self.code, self.pastes = code, 0

    async def ready_to_continue(self, info) -> bool:
        return True

    async def paste_continue(self, info, session_uuid) -> None:
        self.pastes += 1
        raise PasteRefused(self.code, "refused", "s")

    def notify(self, *args, **kwargs) -> None:
        return None


class _State:

    def __init__(self) -> None:
        self.sent, self.dropped, self.entry = False, False, {"tmux": "t", "epoch": 1, "pid": 5, "uuid": "u", "from_id": "a", "to_id": "b",
                                                              "kind": "k", "moved": True, "outcome": "x"}

    def continue_sent(self, record_id): return self.sent
    def mark_continue_sent(self, record_id): self.sent = True
    def owed(self, record_id): return None if self.dropped else self.entry
    def owed_expired(self, record_id): return False
    def bind_owed_pid(self, *args): return None
    def drop_owed(self, record_id): self.dropped = True
    def claim_notice(self, *args): return True


class _Evidence:
    async def body_pid(self, info): return 5


def _passes(code: str, passes: int = 6) -> tuple[int, _State]:
    rotation, state = _Rotation(code), _State()
    info = SimpleNamespace(activity_status="idle", tmux_session="t", session=SimpleNamespace(tmux_created_epoch=1, id="s"))

    async def run() -> None:
        for _ in range(passes):
            await ar._deliver_owed(None, _Evidence(), rotation, state, "r", state.owed("r"), info, {})

    asyncio.run(run())
    return rotation.pastes, state


@pytest.mark.parametrize("code", MAY_BE_IN_THE_BOX)
def test_an_owed_continue_is_never_typed_again_after_it_may_have_landed(code):
    pastes, state = _passes(code)
    assert pastes == 1 and state.sent


@pytest.mark.parametrize("code", NOTHING_PASTED)
def test_an_owed_continue_waits_and_retries_when_nothing_was_pasted(code):
    pastes, state = _passes(code)
    assert pastes == 6 and not state.sent and not state.dropped


@pytest.mark.parametrize("code", MAY_BE_IN_THE_BOX)
def test_the_rotations_own_continue_is_remembered_as_sent_after_a_stop(code):
    rotation, state = _Rotation(code), _State()
    info = SimpleNamespace(tmux_session="t")
    assert asyncio.run(ar._type_continue(rotation, state, info, "r", "u")) == code and state.sent


def test_a_busy_continue_is_not_marked_sent():
    rotation, state = _Rotation("input_box_busy"), _State()
    assert asyncio.run(ar._type_continue(rotation, state, SimpleNamespace(tmux_session="t"), "r", "u")) == "input_box_busy"
    assert not state.sent


@pytest.fixture
def resume_wired(monkeypatch):
    calls = {"pastes": 0, "code": ""}

    async def started(*args):
        return "ses_x"

    async def paste(app_state, session_id, text, options):
        calls["pastes"] += 1
        raise PasteRefused(calls["code"], "refused", session_id)

    monkeypatch.setattr(rar, "_wait_started", started)
    monkeypatch.setattr(guarded_paste, "paste_through_gates", paste)
    return calls


@pytest.mark.parametrize("code", MAY_BE_IN_THE_BOX)
def test_resume_is_typed_once_when_the_first_paste_may_have_landed(resume_wired, code):
    resume_wired["code"] = code
    assert asyncio.run(rar.resume_when_ready(object(), "carnivore_x", settle=0, retry=0)) is False
    assert resume_wired["pastes"] == 1


@pytest.mark.parametrize("code", NOTHING_PASTED)
def test_resume_is_retried_a_bounded_number_of_times_when_nothing_was_pasted(resume_wired, code):
    resume_wired["code"] = code
    assert asyncio.run(rar.resume_when_ready(object(), "carnivore_x", settle=0, retry=0)) is False
    assert resume_wired["pastes"] == rar.ATTEMPTS


def test_every_may_have_landed_code_is_outside_the_nothing_pasted_set():
    assert not set(MAY_BE_IN_THE_BOX) & guarded_paste.NOTHING_PASTED_CODES
    assert set(NOTHING_PASTED) <= guarded_paste.NOTHING_PASTED_CODES
