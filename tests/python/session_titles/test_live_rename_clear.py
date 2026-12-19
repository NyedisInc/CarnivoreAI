
import asyncio
from types import SimpleNamespace
from typing import List, Optional

import pytest

from src.core import tmux_one_shot as t
from src.core.session_titles import live_rename_clear as clear

RULE = "─" * 40
TEXT = "/rename Quarterly mailbox migration and cleanup plan"
TMUX = "carnivore_cleartest"


def _screen(box: str) -> str:
    return "\n".join(["● out", RULE, "❯ " + box, RULE, "  ? for shortcuts"])


class Box:

    def __init__(self, first: str, steps: List[str]) -> None:
        self.now, self.steps, self.keys = first, list(steps), []
        self.backend = SimpleNamespace(write=self.write)

    async def write(self, data: bytes) -> None:
        self.keys.append(data)
        self.now = self.steps.pop(0) if self.steps else self.now

    async def capture(self, backend: object) -> Optional[str]:
        return _screen(self.now)


@pytest.fixture(autouse=True)
def fresh_locks(monkeypatch):
    monkeypatch.setattr(t, "_PASTE_LOCKS", {})


def _run(box: Box, *, typing: bool = False) -> str:
    return asyncio.run(clear.clear_our_text(box.backend, TMUX, TEXT, capture=box.capture, typed_recently=lambda: typing))


def test_a_clear_that_needs_two_presses_presses_twice_and_reports_cleared_only_when_empty():
    box = Box(TEXT, [TEXT[30:], ""])
    assert _run(box) == clear.CLEARED and box.keys == [clear.KEY_CLEAR_LINE] * 2 and box.now == ""


def test_a_box_that_never_empties_is_reported_stuck_after_three_presses():
    box = Box(TEXT, [TEXT[30:]] * 5)
    assert _run(box) == clear.STUCK and len(box.keys) == clear.MAX_CLEAR_PRESSES


def test_the_owners_text_appearing_midway_stops_the_presses():
    box = Box(TEXT, [TEXT[30:] + " my own words"])
    assert _run(box) == clear.OWNER_TEXT and len(box.keys) == 1


def test_returned_to_box_inside_the_callers_own_hold_does_not_wait_on_itself():
    async def run() -> str:
        box = Box(TEXT, [""])
        async with t.pane_lock(TMUX):
            with t.caller_holds_lock(TMUX):
                return await asyncio.wait_for(
                    clear.clear_our_text(box.backend, TMUX, TEXT, capture=box.capture, typed_recently=lambda: False), 2)

    assert asyncio.run(run()) == clear.CLEARED


def test_without_a_hold_another_sender_is_waited_for():
    async def run() -> None:
        box = Box(TEXT, [""])
        async with t.pane_lock(TMUX):
            await asyncio.wait_for(
                clear.clear_our_text(box.backend, TMUX, TEXT, capture=box.capture, typed_recently=lambda: False), 0.2)

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(run())
