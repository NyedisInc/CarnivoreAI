from __future__ import annotations

from typing import Optional

from src.core.attention.evidence import REASON_INPUT, STATE_NEEDS_USER
from src.core.attention.ledger import Transition
from src.core.session_activity import EVENT_NOTIFICATION, EVENT_PERMISSION_REQUEST


def toast_kind_for(transition: Transition) -> Optional[str]:
    if transition.state == STATE_NEEDS_USER:
        if transition.reason == REASON_INPUT:
            return EVENT_NOTIFICATION
        return EVENT_PERMISSION_REQUEST
    return None
