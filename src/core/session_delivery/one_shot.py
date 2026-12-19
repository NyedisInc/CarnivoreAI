
from __future__ import annotations

from typing import Any, FrozenSet, Mapping

import structlog

from src.core.session_delivery import port
from src.core.session_one_shot_gate import (
    BODY_EMPTY, BODY_HAS_ESCAPE, BODY_NOT_UTF8, BODY_TOO_LARGE, BUDGET_HELD, DIALOG_UNREADABLE, PANE_DIALOG_OPEN,
    PANE_NOT_AN_AGENT,
)
from src.core.sessions.guarded_paste import (
    PASTE_FAILED, PASTE_NOT_SETTLED, PASTE_NOT_SUBMITTED, PASTE_UNSUPPORTED, RECEIVER_INSTANCE_CHANGED, SESSION_GONE,
    SESSION_NOT_FOUND, SESSION_ROTATING, DELIVERY_UNCERTAIN, INPUT_BOX_BUSY, INPUT_BOX_UNREAD, RETURNED_TO_BOX,
    PasteRefused,
)

log = structlog.get_logger(__name__)

ADAPTER_NAME: str = "tmux"

_REFUSED = port.RefusalRule(port.HTTP_REFUSED)
_HELD = port.RefusalRule(port.HTTP_REFUSED, disposition=port.DISPOSITION_HELD)
_UNCERTAIN = port.RefusalRule(port.HTTP_REFUSED, disposition=port.DISPOSITION_UNCERTAIN)
TMUX_RULES: Mapping[str, port.RefusalRule] = {
    SESSION_NOT_FOUND: port.RefusalRule(404),
    PASTE_FAILED: port.RefusalRule(500, port.BODY_API_ERROR),
    **{code: _HELD for code in (PANE_NOT_AN_AGENT, PANE_DIALOG_OPEN, DIALOG_UNREADABLE, SESSION_GONE, INPUT_BOX_BUSY,
                                INPUT_BOX_UNREAD, PASTE_NOT_SETTLED, SESSION_ROTATING)},
    **{code: _UNCERTAIN for code in (DELIVERY_UNCERTAIN,)},
    **{code: _REFUSED for code in (
        BUDGET_HELD, BODY_HAS_ESCAPE, BODY_EMPTY, BODY_TOO_LARGE, BODY_NOT_UTF8, RECEIVER_INSTANCE_CHANGED,
        PASTE_NOT_SUBMITTED, PASTE_UNSUPPORTED, RETURNED_TO_BOX)},
}
port.register_rules(ADAPTER_NAME, TMUX_RULES)


def to_port_refusal(refusal: PasteRefused) -> port.DeliveryRefused:
    return port.DeliveryRefused(ADAPTER_NAME, refusal.code, refusal.message, refusal.session_id)


class TmuxPasteAdapter:

    name: str = ADAPTER_NAME
    outbound_states: FrozenSet[str] = frozenset({
        port.DISPOSITION_HELD, port.DISPOSITION_UNCERTAIN, port.DISPOSITION_FAILED, port.STATE_RETURNED_TO_BOX})

    def __init__(self, app_state: Any, *, fresh_dialog_check: bool = False, require_empty_input: bool = False) -> None:
        self._app_state = app_state
        self._fresh_dialog_check = fresh_dialog_check
        self._require_empty_input = require_empty_input

    async def deliver(self, session_id: str, item: port.SessionInput) -> port.Receipt:
        from src.core.sessions import channel_delivery

        if not isinstance(item, port.TextInput):
            raise port.DeliveryRefused(ADAPTER_NAME, port.INPUT_KIND_UNSUPPORTED, f"{type(item).__name__} is not built yet", session_id)
        extra = {"require_empty_input": True} if self._require_empty_input else {}
        try:
            sent = await channel_delivery.deliver_through_gates(
                self._app_state, session_id, item.text, item.meta, fresh_dialog_check=self._fresh_dialog_check, **extra)
        except PasteRefused as refusal:
            raise to_port_refusal(refusal) from refusal
        return port.PositionalReceipt(adapter=ADAPTER_NAME, sent_at_pos=None, body_norm=port.normalize_body(sent.sent_text),
                                      delivered_via=sent.delivered_via)
