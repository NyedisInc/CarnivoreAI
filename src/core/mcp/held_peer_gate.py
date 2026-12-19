
from __future__ import annotations

from typing import Any, Optional

import structlog

from src.core.approvals import held_peer_message
from src.core.approvals import dialog_gate

logger = structlog.get_logger()


async def pane_text(app: Any, info: Any) -> Optional[str]:
    name = getattr(info, "tmux_session", None)
    if not name:
        return None
    return await dialog_gate._default_capture(app.state.session_manager, str(name))


async def shows_held_peer_message(app: Any, info: Any) -> bool:
    try:
        text = await pane_text(app, info)
    except (OSError, RuntimeError, ValueError, AttributeError) as exc:
        logger.warning("held_peer_gate_pane_unread", error=str(exc)[:200])
        return True
    if text is None:
        logger.warning("held_peer_gate_pane_unread", error="no capture")
        return True
    return held_peer_message.is_owner_screen(text.splitlines())
