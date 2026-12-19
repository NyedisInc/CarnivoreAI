import asyncio

import pytest

from src.core import tmux_one_shot as t
from src.core.session_delivery import input_box, input_lock
from src.core.session_delivery.box_guard import PasteBoxBusyError
from tests.python.tmux_one_shot.test_one_shot_owner_typing import NarrowPane, _fast  # noqa: F401

CLAUDE = input_box.FAMILY_CLAUDE


class PrependPane(NarrowPane):

    async def _write_via_paste_buffer(self, data, bracketed=True):
        self.box, self.pasted = self.box + data.decode(), True

    async def write(self, data: bytes) -> None:
        self.box += data.decode()


class KeyDuringFirstReadPane(PrependPane):

    typed = False

    async def _run_tmux(self, *args, check=False, **kw):
        result = await super()._run_tmux(*args, check=check, **kw)
        if not self.typed:
            self.typed = True
            if input_lock.admit(self.tmux_session, "Z") is input_lock.Admission.PASS:
                self.box += "Z"
        return result


def _type_during_lookup(monkeypatch, pane: PrependPane) -> None:
    def start(cls, backend, text):
        pane.box += "Z"
        return cls(text[-80:], None)

    monkeypatch.setattr(t._Delivery, "start", classmethod(start))


def test_a_browser_key_typed_while_the_box_is_being_read_is_held_not_put_in_front_of_the_body():
    pane = KeyDuringFirstReadPane()
    asyncio.run(t.paste_and_submit(pane, "/rename Spike", family=CLAUDE))
    assert pane.submitted == ["/rename Spike"] and pane.box == "Z"


def test_a_terminal_key_typed_during_the_lookup_is_found_by_the_read_before_the_paste(monkeypatch):
    pane = PrependPane()
    _type_during_lookup(monkeypatch, pane)
    with pytest.raises(PasteBoxBusyError):
        asyncio.run(t.paste_and_submit(pane, "/rename Spike", family=CLAUDE))
    assert pane.pasted is False and pane.box == "Z" and pane.enters == 0
