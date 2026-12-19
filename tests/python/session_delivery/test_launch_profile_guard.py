from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Optional

import pytest

from src.config import wrapper_reader
from src.core.session_delivery import input_lock
from src.core.sessions import guarded_paste
from src.core.tmux_backend import TmuxBackend
from tests.python.tmux_one_shot.test_one_shot_owner_typing import NarrowPane, _fast  # noqa: F401

BODY = "/rename Spike"
TYPED = " please fix"
WRAPPERS = [
    {"id": "claude-skip-permissions", "family": "claude"},
    {"id": "my-odd-profile-7", "family": "claude"},
    {"id": "codex-yolo", "family": "codex"},
    {"id": "claude-fast", "family": "custom", "agent": {"process": "agy", "rules": "agy"}},
]


class ProfilePane(NarrowPane):

    _running = True
    paste_and_submit = TmuxBackend.paste_and_submit


@pytest.fixture(autouse=True)
def _wrappers(monkeypatch):
    monkeypatch.setattr(wrapper_reader, "configured_wrappers", lambda: WRAPPERS)
    input_lock._WINDOWS.clear()
    yield
    input_lock._WINDOWS.clear()


def _send(pane: ProfilePane, agent_type: str, *, option: bool, measured: Optional[str] = None) -> Optional[str]:
    async def gate() -> None:
        return None

    clean = SimpleNamespace(text=BODY, byte_length=len(BODY), stripped_count=0)
    extra = {"require_empty_input": True} if option else {}
    gated = guarded_paste.GatedBody(SimpleNamespace(tmux_session=pane.tmux_session, agent_type=agent_type), pane, clean, gate,
                                    None, None, None, agent_type=agent_type, agent_family=measured, **extra)
    try:
        asyncio.run(guarded_paste.paste_gated(gated, "ses_1"))
    except guarded_paste.PasteRefused as refusal:
        return refusal.code
    return None


def _stopped(pane: ProfilePane, code: Optional[str]) -> bool:
    return code == guarded_paste.RETURNED_TO_BOX and pane.enters == 0 and pane.submitted == [] and pane.box == BODY + TYPED


def _delivered_with_typing(pane: ProfilePane, code: Optional[str]) -> bool:
    return code is None and pane.enters == 1 and pane.submitted == [BODY + TYPED]


@pytest.mark.parametrize("option", [False, True])
@pytest.mark.parametrize("profile", ["claude-skip-permissions", "my-odd-profile-7"])
def test_a_claude_launch_profile_is_compared_before_every_enter(profile, option):
    pane = ProfilePane(typing=TYPED)
    assert _stopped(pane, _send(pane, profile, option=option))


def test_a_clean_send_through_a_claude_launch_profile_is_delivered():
    pane = ProfilePane()
    assert _send(pane, "claude-skip-permissions", option=True) is None and pane.submitted == [BODY]


def test_a_codex_profile_is_compared_only_when_the_owners_typing_is_protected():
    plain = ProfilePane(typing=TYPED)
    assert _delivered_with_typing(plain, _send(plain, "codex-yolo", option=False))
    protected = ProfilePane(typing=TYPED)
    assert _stopped(protected, _send(protected, "codex-yolo", option=True))


def test_an_antigravity_profile_is_told_by_its_family_not_its_name():
    plain = ProfilePane(typing=TYPED)
    assert _delivered_with_typing(plain, _send(plain, "claude-fast", option=False))
    protected = ProfilePane(typing=TYPED)
    assert _stopped(protected, _send(protected, "claude-fast", option=True))
    clean = ProfilePane()
    assert _send(clean, "claude-fast", option=True) is None and clean.submitted == [BODY]


def test_an_antigravity_pane_with_no_readable_box_stops_a_protected_send_only():

    class NoBox(ProfilePane):
        def screen(self, escapes: bool) -> bytes:
            return b"agy is thinking\nno input box here" if self.pasted else super().screen(escapes)

    assert _send(NoBox(), "claude-fast", option=True) in (guarded_paste.RETURNED_TO_BOX, guarded_paste.DELIVERY_UNCERTAIN)
    plain = NoBox()
    assert _send(plain, "claude-fast", option=False) == guarded_paste.PASTE_NOT_SUBMITTED and plain.enters >= 1


@pytest.mark.parametrize("option", [False, True])
def test_a_deleted_profile_follows_the_measured_family(option):
    pane = ProfilePane(typing=TYPED)
    assert _stopped(pane, _send(pane, "a-profile-since-deleted", option=option, measured="claude"))


def test_a_deleted_profile_with_no_evidence_is_never_a_guessed_claude():
    plain = ProfilePane(typing=TYPED)
    assert _delivered_with_typing(plain, _send(plain, "a-profile-since-deleted", option=False))
    protected = ProfilePane(typing=TYPED)
    assert _stopped(protected, _send(protected, "a-profile-since-deleted", option=True))


def test_a_deleted_profile_measured_as_custom_is_not_compared_without_the_option():
    pane = ProfilePane(typing=TYPED)
    assert _delivered_with_typing(pane, _send(pane, "a-profile-since-deleted", option=False, measured="custom"))


@pytest.mark.parametrize("option", [False, True])
@pytest.mark.parametrize("record", ["claude", ""])
def test_an_adopted_session_is_compared(record, option):
    pane = ProfilePane(typing=TYPED)
    assert _stopped(pane, _send(pane, record, option=option))


def test_an_unmeasured_stand_in_is_not_compared_without_the_option():
    async def gate() -> None:
        return None

    pane = ProfilePane(typing=TYPED)
    clean = SimpleNamespace(text=BODY, byte_length=len(BODY), stripped_count=0)
    gated = guarded_paste.GatedBody(SimpleNamespace(tmux_session=pane.tmux_session, agent_type=None), pane, clean, gate, None, None, None)
    asyncio.run(guarded_paste.paste_gated(gated, "ses_1"))
    assert pane.submitted == [BODY + TYPED]
