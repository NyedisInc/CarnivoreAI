import asyncio

import pytest

from src.core import tmux_one_shot as t
from tests.python.tmux_one_shot.test_one_shot_owner_typing import NarrowPane, _fast  # noqa: F401


@pytest.fixture(autouse=True)
def fresh_locks(monkeypatch):
    monkeypatch.setattr(t, "_PASTE_LOCKS", {})


def test_a_send_inside_the_callers_own_hold_goes_through():
    async def run() -> NarrowPane:
        pane = NarrowPane()
        async with t.pane_lock(pane.tmux_session):
            with t.caller_holds_lock(pane.tmux_session):
                await asyncio.wait_for(t.paste_and_submit(pane, "/rename A", require_empty_input=True), 5)
        return pane

    assert asyncio.run(run()).submitted == ["/rename A"]


def test_without_the_declaration_a_send_waits_on_the_held_lock():
    async def run() -> None:
        pane = NarrowPane()
        async with t.pane_lock(pane.tmux_session):
            await asyncio.wait_for(t.paste_and_submit(pane, "/rename A"), 0.3)

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(run())
