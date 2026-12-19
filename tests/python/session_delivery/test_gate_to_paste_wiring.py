from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Optional

import pytest

from src.config import wrapper_reader
from src.core.session_delivery import input_lock
from src.core.session_startup_gate import GATE_READY
from src.core.session_status import STATUS_IDLE
from src.core.sessions import guarded_paste
from src.core.tmux_backend import TmuxBackend
from src.core.tmux_listing import TmuxListing
from tests.helpers.one_shot_fakes import FakeInfo, FakeManager, FakeRegistry
from tests.python.tmux_one_shot.test_one_shot_owner_typing import NarrowPane, _fast  # noqa: F401

BODY = "/rename Spike"
TYPED = " please fix"
SESSION_ID = "ses_profile"
WRAPPERS = [{"id": "claude-skip-permissions", "family": "claude"}, {"id": "no-family-profile"}]


class GatedPane(NarrowPane):

    _running = True
    paste_and_submit = TmuxBackend.paste_and_submit

    def list_pane_status_all(self) -> TmuxListing:
        return TmuxListing.answered([{"name": self.tmux_session, "pane_dead": "0", "pane_current_command": "2.1.348", "pid": 4321,
                                      "status": "running", "created_at_epoch": 1755000000}])


@pytest.fixture(autouse=True)
def _wrappers(monkeypatch):
    monkeypatch.setattr(wrapper_reader, "configured_wrappers", lambda: WRAPPERS)
    input_lock._WINDOWS.clear()
    yield
    input_lock._WINDOWS.clear()


def _state(pane: GatedPane, info: FakeInfo) -> SimpleNamespace:
    session = SimpleNamespace(tmux_session=pane.tmux_session, agent_type=info.agent_type)
    return SimpleNamespace(services=SimpleNamespace(registry=FakeRegistry({SESSION_ID: session}, {SESSION_ID: pane})),
                           session_manager=FakeManager(info))


def _info(agent_type: str, family: Optional[str], source: Optional[str]) -> FakeInfo:
    info = FakeInfo(STATUS_IDLE, GATE_READY, agent_type, family)
    info.agent_family_source = source
    return info


def _send(pane: GatedPane, info: FakeInfo, options: guarded_paste.GateOptions = guarded_paste.GateOptions(idle_only=True)) -> Optional[str]:
    async def run() -> None:
        gated = await guarded_paste.check_through_gates(_state(pane, info), SESSION_ID, BODY, options)
        await guarded_paste.paste_gated(gated, SESSION_ID)

    try:
        asyncio.run(run())
    except guarded_paste.PasteRefused as refusal:
        return refusal.code
    return None


@pytest.mark.parametrize("family, source", [("claude", "wrapper"), (None, None)])
def test_a_key_typed_after_the_paste_into_a_launch_profile_session_stops_the_enter(family, source):
    pane = GatedPane(typing=TYPED)
    code = _send(pane, _info("claude-skip-permissions", family, source))
    assert code == guarded_paste.RETURNED_TO_BOX
    assert pane.enters == 0 and pane.submitted == [] and pane.box == BODY + TYPED


def test_a_clean_send_to_a_launch_profile_session_is_delivered():
    pane = GatedPane()
    assert _send(pane, _info("claude-skip-permissions", "claude", "wrapper")) is None and pane.submitted == [BODY]


def test_a_draft_in_the_box_holds_the_send_and_pastes_nothing():
    pane = GatedPane()
    pane.box = "my unfinished thought"
    code = _send(pane, _info("claude-skip-permissions", "claude", "wrapper"))
    assert code == guarded_paste.INPUT_BOX_BUSY
    assert pane.pasted is False and pane.enters == 0 and pane.box == "my unfinished thought"


def test_a_held_send_counts_as_nothing_landed_and_nothing_pasted():
    pane = GatedPane()
    pane.box = "words"

    async def run() -> guarded_paste.PasteRefused:
        gated = await guarded_paste.check_through_gates(_state(pane, _info("claude-skip-permissions", "claude", "wrapper")), SESSION_ID, BODY, guarded_paste.GateOptions(idle_only=True))
        try:
            await guarded_paste.paste_gated(gated, SESSION_ID)
        except guarded_paste.PasteRefused as refusal:
            return refusal
        raise AssertionError("the send should have been held")

    refusal = asyncio.run(run())
    assert refusal.code == guarded_paste.INPUT_BOX_BUSY and refusal.nothing_landed and refusal.nothing_pasted


def test_the_draft_is_still_there_after_two_held_sends_and_the_next_clean_send_goes_out():
    pane = GatedPane()
    pane.box = "draft"
    info = _info("claude-skip-permissions", "claude", "wrapper")
    assert [_send(pane, info), _send(pane, info)] == [guarded_paste.INPUT_BOX_BUSY] * 2 and pane.box == "draft"
    pane.box = ""
    assert _send(pane, info) is None and pane.submitted == [BODY]


def test_an_unreadable_box_does_not_newly_hold_an_ordinary_send():
    class NoBox(GatedPane):
        def screen(self, escapes: bool) -> bytes:
            return b"zsh\n$ " if not self.pasted else super().screen(escapes)

    pane = NoBox()
    assert _send(pane, _info("claude-skip-permissions", "claude", "wrapper")) != guarded_paste.INPUT_BOX_BUSY
    assert pane.pasted is True


def test_the_family_recorded_for_the_session_outranks_todays_profile_config():
    assert guarded_paste.declared_family("claude-skip-permissions", "codex", "launched") == "codex"
    assert guarded_paste.declared_family("no-family-profile", "codex", "fingerprint") == "codex"
    assert guarded_paste.declared_family("no-family-profile", "claude", "derived_deepest") == "claude"
    assert guarded_paste.declared_family("no-family-profile", "custom", "inferred_process") is None
    assert guarded_paste.declared_family("claude-skip-permissions", None, None) == "claude"
    assert guarded_paste.declared_family("", "codex", "launched") == "claude"
