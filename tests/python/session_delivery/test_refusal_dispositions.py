
from __future__ import annotations

import pytest

from src.core.session_delivery import one_shot, port  # noqa: F401
from src.core.sessions import guarded_paste as gp


@pytest.mark.parametrize("code, kind", [
    ("pane_dialog_open", port.DISPOSITION_HELD), ("dialog_unreadable", port.DISPOSITION_HELD),
    ("pane_not_an_agent", port.DISPOSITION_HELD), ("session_gone", port.DISPOSITION_HELD),
    (gp.INPUT_BOX_BUSY, port.DISPOSITION_HELD), (gp.INPUT_BOX_UNREAD, port.DISPOSITION_HELD),
    ("paste_not_settled", port.DISPOSITION_HELD), (gp.DELIVERY_UNCERTAIN, port.DISPOSITION_UNCERTAIN),
    (gp.RETURNED_TO_BOX, port.DISPOSITION_FAILED),
    ("body_empty", port.DISPOSITION_FAILED), (gp.PASTE_FAILED, port.DISPOSITION_FAILED),
])
def test_the_tmux_rows_carry_their_disposition(code, kind):
    assert port.disposition(port.DeliveryRefused("tmux", code)) == kind


def test_an_unmapped_code_fails_rather_than_holds():
    assert port.disposition(port.DeliveryRefused("tmux", "nobody_knows")) == port.DISPOSITION_FAILED


def test_a_stopped_send_becomes_the_matching_paste_refusal(monkeypatch):
    import asyncio

    from src.core.session_delivery import send_guard as sg

    class Backend:
        async def paste_and_submit(self, text, gate=None, family=None):
            raise sg.PasteStoppedError(self.state, "abort_key")

    class Gated:
        session = type("S", (), {"tmux_session": "x", "agent_type": "claude"})()
        clean = type("C", (), {"text": "hi", "byte_length": 2, "stripped_count": 0})()
        pane_command = activity_status = startup_gate = None
        agent_type = "claude"
        agent_family = "claude"
        agent_family_source = "wrapper"
        process_family = session_label = None
        require_empty_input = False
        gate = None

    for state, code in ((sg.STATE_RETURNED_TO_BOX, gp.RETURNED_TO_BOX), (sg.STATE_UNCERTAIN, gp.DELIVERY_UNCERTAIN)):
        backend = Backend()
        backend.state = state
        gated = Gated()
        gated.backend = backend
        with pytest.raises(gp.PasteRefused) as refused:
            asyncio.run(gp.paste_gated(gated, "ses_1"))
        assert refused.value.code == code and not refused.value.nothing_landed


def test_the_tmux_adapter_declares_every_state_it_can_raise():
    from src.core.session_delivery import send_guard

    declared = one_shot.TmuxPasteAdapter.outbound_states
    assert {rule.disposition for rule in one_shot.TMUX_RULES.values()} <= declared
    assert {send_guard.STATE_RETURNED_TO_BOX, send_guard.STATE_UNCERTAIN} <= declared
