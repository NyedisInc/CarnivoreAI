from __future__ import annotations

import asyncio

from src.core.session_delivery.send_guard import STATE_UNCERTAIN, PasteStoppedError
from src.core.sessions import guarded_paste, unsent_alert
from src.core.tmux_one_shot import PasteNotSubmittedError
from tests.python.session_delivery.test_gate_to_paste_wiring import (  # noqa: F401
    BODY, SESSION_ID, TYPED, GatedPane, _info, _send, _state, _wrappers)
from tests.python.session_delivery.test_unsent_alert import PROFILE, _reset_memory, alerts  # noqa: F401

INFO = _info(PROFILE, "claude", "wrapper")


class UncertainPane(GatedPane):

    async def paste_and_submit(self, text, **kwargs):
        raise PasteStoppedError(STATE_UNCERTAIN, "box_unreadable")


class NotSubmittedPane(GatedPane):

    left = True

    async def paste_and_submit(self, text, **kwargs):
        self.box = BODY if self.left else ""
        raise PasteNotSubmittedError("the pane did not visibly change")


def test_a_clean_send_clears_an_alert_raised_before_a_restart(alerts):
    pane = GatedPane(typing=TYPED)
    assert _send(pane, INFO) == guarded_paste.RETURNED_TO_BOX and len(alerts()) == 1
    _reset_memory()
    assert len(alerts()) == 1
    pane.box, pane.typing = "", []
    assert _send(pane, INFO) is None
    assert alerts() == []


def test_the_alert_clears_when_the_owner_empties_the_box_and_nothing_else_is_sent(alerts, monkeypatch):
    monkeypatch.setattr(unsent_alert, "RECHECK_DELAYS", (0.01, 0.01, 0.01))
    pane = GatedPane(typing=TYPED)

    async def run() -> int:
        gated = await guarded_paste.check_through_gates(_state(pane, INFO), SESSION_ID, BODY, guarded_paste.GateOptions(idle_only=True))
        try:
            await guarded_paste.paste_gated(gated, SESSION_ID)
        except guarded_paste.PasteRefused:
            pass
        assert len(alerts()) == 1 and unsent_alert._rechecks
        pane.box, pane.typing = "", []
        await asyncio.sleep(0.2)
        return len(alerts())

    assert asyncio.run(run()) == 0
    assert not unsent_alert._rechecks


def test_the_recheck_leaves_the_alert_while_text_is_still_in_the_box(alerts):
    async def run() -> int:
        async def still_there() -> str:
            return "my words"
        await unsent_alert.raise_unsent("cloude_x", "x", reader=still_there)
        await unsent_alert._recheck("cloude_x", still_there, delays=(0, 0))
        return len(alerts())

    assert asyncio.run(run()) == 1


def test_a_rename_that_took_its_own_text_back_raises_no_alert(alerts):
    pane = GatedPane(typing=TYPED)

    async def run() -> None:
        gated = await guarded_paste.check_through_gates(_state(pane, INFO), SESSION_ID, BODY, guarded_paste.GateOptions(idle_only=True))

        async def took_back() -> bool:
            pane.box = ""
            return True

        await guarded_paste.paste_gated(gated, SESSION_ID, take_back=took_back)

    try:
        asyncio.run(run())
    except guarded_paste.PasteRefused as refusal:
        assert refusal.code == guarded_paste.RETURNED_TO_BOX
    assert alerts() == []


def test_a_rename_that_could_not_take_its_text_back_does_raise_it(alerts):
    pane = GatedPane(typing=TYPED)

    async def run() -> None:
        gated = await guarded_paste.check_through_gates(_state(pane, INFO), SESSION_ID, BODY, guarded_paste.GateOptions(idle_only=True))

        async def could_not() -> bool:
            return False

        await guarded_paste.paste_gated(gated, SESSION_ID, take_back=could_not)

    try:
        asyncio.run(run())
    except guarded_paste.PasteRefused:
        pass
    assert len(alerts()) == 1


def test_an_uncertain_stop_says_it_may_not_have_been_sent(alerts):
    assert _send(UncertainPane(), INFO) == guarded_paste.DELIVERY_UNCERTAIN
    rows = alerts()
    assert len(rows) == 1
    assert (rows[0]["title_key"], rows[0]["detail_key"]) == (unsent_alert.UNCERTAIN_TITLE_KEY, unsent_alert.UNCERTAIN_DETAIL_KEY)


def test_a_paste_not_submitted_with_text_left_in_the_box_raises_the_alert(alerts):
    assert _send(NotSubmittedPane(), INFO) == guarded_paste.PASTE_NOT_SUBMITTED
    rows = alerts()
    assert len(rows) == 1 and rows[0]["title_key"] == unsent_alert.TITLE_KEY


def test_a_paste_not_submitted_with_an_empty_box_raises_nothing(alerts):
    pane = NotSubmittedPane()
    pane.left = False
    assert _send(pane, INFO) == guarded_paste.PASTE_NOT_SUBMITTED
    assert alerts() == []


def test_the_catalog_carries_both_wordings():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[3] / "client/js/i18n/catalog.en.js").read_text()
    for key in (unsent_alert.UNCERTAIN_TITLE_KEY, unsent_alert.UNCERTAIN_DETAIL_KEY):
        assert f"'{key}':" in text
