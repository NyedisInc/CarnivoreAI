import asyncio

import pytest

from src.core import tmux_one_shot as t
from src.core.session_delivery import input_box
from src.core.session_delivery.box_guard import PasteBoxBusyError
from tests.python.tmux_one_shot.test_one_shot_owner_typing import NarrowPane, _fast  # noqa: F401

CLAUDE = input_box.FAMILY_CLAUDE


def _send(pane: NarrowPane, body: str = "/rename Spike", **kw) -> None:
    asyncio.run(t.paste_and_submit(pane, body, **kw))


def test_a_draft_in_the_box_refuses_the_send_and_pastes_nothing():
    pane = NarrowPane()
    pane.box = "my half typed message"
    with pytest.raises(PasteBoxBusyError):
        _send(pane, family=CLAUDE)
    assert pane.pasted is False and pane.enters == 0 and pane.box == "my half typed message"


def test_a_pasted_placeholder_the_owner_left_in_the_box_is_a_draft_too():
    pane = NarrowPane()
    pane.box = "[Pasted text #1 +40 lines]"
    with pytest.raises(PasteBoxBusyError):
        _send(pane, family=CLAUDE)
    assert pane.pasted is False


def test_an_empty_box_with_the_dim_hint_is_not_a_draft():
    pane = NarrowPane()
    pane.enters = 1
    _send(pane, family=CLAUDE)
    assert pane.submitted == ["/rename Spike"]


def test_a_pane_with_no_family_keeps_its_behavior_with_a_draft_present():
    pane = NarrowPane()
    pane.box = "draft"
    _send(pane)
    assert pane.pasted is True


def test_a_screen_with_no_box_is_unread_not_a_draft():
    class NoBox(NarrowPane):
        def screen(self, escapes: bool) -> bytes:
            rule = ("─" * 40).encode()
            return b"answer\n" + rule + b"\nsome words\n" + rule if not self.pasted else super().screen(escapes)

    pane = NoBox()
    _send(pane, family=CLAUDE)
    assert pane.pasted is True
