import asyncio
from types import SimpleNamespace

import pytest

from src.core.session_delivery.box_guard import PasteReturnedToBoxError
from src.core.sessions import guarded_paste


class Backend:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    async def paste_and_submit(self, text, gate=None, **kw):
        self.calls.append(kw)
        if self.fail:
            raise self.fail


def _gated(backend, option):
    async def gate():
        return None

    clean = SimpleNamespace(text="/rename A", byte_length=9, stripped_count=0)
    return guarded_paste.GatedBody(SimpleNamespace(tmux_session="t", agent_type="claude"), backend, clean, gate, None, None, None, option)


def test_the_option_rides_only_when_set():
    plain, guarded = Backend(), Backend()
    asyncio.run(guarded_paste.paste_gated(_gated(plain, False), "s"))
    asyncio.run(guarded_paste.paste_gated(_gated(guarded, True), "s"))
    assert plain.calls == [{}] and guarded.calls == [{"require_empty_input": True}]


def test_a_withheld_enter_is_returned_to_box():
    with pytest.raises(guarded_paste.PasteRefused) as raised:
        asyncio.run(guarded_paste.paste_gated(_gated(Backend(PasteReturnedToBoxError("x")), True), "s"))
    assert raised.value.code == guarded_paste.RETURNED_TO_BOX
