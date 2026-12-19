import asyncio
from typing import List

import pytest

from src.core import tmux_one_shot as t
from src.core.session_delivery.box_guard import PasteReturnedToBoxError

WIDTH = 40
DIM_HINT = "run the tests"


class NarrowPane:

    tmux_session = "cloude_probe"

    def __init__(self, typing: str = "", width: int = WIDTH):
        self.box, self.history, self.enters, self.submitted = "", [], 0, []
        self.typing, self.width, self.pasted = list(typing), width, False

    def _wrap(self, text: str) -> List[str]:
        return [text[i:i + self.width] for i in range(0, len(text), self.width)] or [""]

    def screen(self, escapes: bool) -> bytes:
        if self.box:
            rows = self._wrap("❯ " + self.box)
        else:
            hint = f"\x1b[2m{DIM_HINT}\x1b[0m" if escapes else DIM_HINT
            rows = ["❯ " + (hint if self.enters else "")]
        rule = "─" * self.width
        return "\n".join(self.history + [rule] + rows + [rule, "  ? for shortcuts"]).encode()

    async def _run_tmux(self, *args, check=False, **kw):
        if self.pasted and self.typing:
            self.box += self.typing.pop(0)
        return 0, self.screen("-e" in args), b""

    async def _write_via_paste_buffer(self, data, bracketed=True):
        self.box, self.pasted = data.decode(), True

    async def _write_via_hex_keys(self, data):
        self.enters += 1
        if self.box:
            self.submitted.append(self.box)
            self.history += self._wrap("❯ " + self.box)
            self.box = ""


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(t, "QUIET_SECONDS", 0.05)
    monkeypatch.setattr(t, "SUBMIT_VERIFY_SECONDS", 0.2)
    monkeypatch.setattr(t._Delivery, "start", classmethod(lambda cls, backend, text: cls(text[-80:], None)))


def test_a_key_typed_before_the_enter_is_never_submitted():
    pane = NarrowPane(typing=" please fix")
    with pytest.raises(PasteReturnedToBoxError):
        asyncio.run(t.paste_and_submit(pane, "/rename Spike", require_empty_input=True))
    assert pane.enters == 0 and pane.submitted == [] and pane.box.startswith("/rename Spike")


def test_without_the_option_the_old_behavior_is_unchanged():
    pane = NarrowPane(typing=" please fix")
    asyncio.run(t.paste_and_submit(pane, "/rename Spike"))
    assert pane.enters == 1 and pane.submitted == ["/rename Spike please fix"]


def test_a_clean_send_submits_with_one_enter():
    pane = NarrowPane()
    asyncio.run(t.paste_and_submit(pane, "/rename Spike", require_empty_input=True))
    assert pane.enters == 1 and pane.submitted == ["/rename Spike"]


def test_a_long_name_in_a_narrow_pane_with_a_dim_hint_is_delivered():
    pane = NarrowPane()
    body = "/rename Quarterly mailbox migration and cleanup plan for the whole office"
    asyncio.run(t.paste_and_submit(pane, body, require_empty_input=True))
    assert pane.enters == 1 and pane.submitted == [body]


def test_a_key_typed_after_a_wrapped_body_is_still_caught():
    pane = NarrowPane(typing="x")
    body = "/rename Quarterly mailbox migration and cleanup plan for the whole office"
    with pytest.raises(PasteReturnedToBoxError):
        asyncio.run(t.paste_and_submit(pane, body, require_empty_input=True))
    assert pane.enters == 0
