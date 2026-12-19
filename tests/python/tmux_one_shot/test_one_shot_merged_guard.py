import asyncio

import pytest

from src.core import tmux_one_shot as t
from src.core.session_delivery import box_guard, input_box, input_lock
from src.core.session_delivery.send_guard import PasteStoppedError
from tests.python.tmux_one_shot.test_one_shot_owner_typing import NarrowPane, _fast  # noqa: F401

BODY = "/rename Spike"


@pytest.fixture(autouse=True)
def _clean_windows():
    input_lock._WINDOWS.clear()
    yield
    input_lock._WINDOWS.clear()


def _send(pane: NarrowPane, **kwargs) -> None:
    asyncio.run(t.paste_and_submit(pane, BODY, **kwargs))


@pytest.mark.parametrize("family", [None, input_box.FAMILY_CLAUDE, input_box.FAMILY_CODEX])
def test_a_key_typed_before_the_enter_stops_every_family_when_the_owners_typing_is_protected(family):
    pane = NarrowPane(typing=" please fix")
    with pytest.raises(box_guard.PasteReturnedToBoxError) as stopped:
        _send(pane, require_empty_input=True, family=family)
    assert pane.enters == 0 and pane.submitted == [] and pane.box.startswith(BODY)
    assert isinstance(stopped.value, PasteStoppedError)


def test_a_claude_pane_is_compared_without_the_option():
    pane = NarrowPane(typing=" please fix")
    with pytest.raises(PasteStoppedError):
        _send(pane, family=input_box.FAMILY_CLAUDE)
    assert pane.enters == 0 and pane.submitted == []


@pytest.mark.parametrize("family", [None, input_box.FAMILY_CODEX])
def test_codex_and_undeclared_panes_are_not_compared_unless_the_option_asks(family):
    pane = NarrowPane(typing=" please fix")
    _send(pane, family=family)
    assert pane.enters == 1 and pane.submitted == [BODY + " please fix"]


def test_the_abort_flag_stops_an_undeclared_pane_before_its_enter():
    pane = NarrowPane()
    original = pane._write_via_paste_buffer

    async def paste_then_abort(data, bracketed=True):
        await original(data, bracketed)
        input_lock.abort_send(pane.tmux_session, input_lock.REASON_INTERRUPT)

    pane._write_via_paste_buffer = paste_then_abort
    with pytest.raises(PasteStoppedError) as stopped:
        _send(pane)
    assert stopped.value.reason == input_lock.REASON_INTERRUPT and pane.enters == 0


def test_an_undrawn_box_stops_a_protected_send_of_any_family():

    class NoBox(NarrowPane):
        def screen(self, escapes: bool) -> bytes:
            return b"Do you want to proceed?\n1. Yes\n2. No" if self.pasted else super().screen(escapes)

    with pytest.raises(PasteStoppedError) as stopped:
        _send(NoBox(), require_empty_input=True, family=input_box.FAMILY_CODEX)
    assert stopped.value.reason == input_lock.REASON_BOX_UNREAD
