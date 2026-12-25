
from __future__ import annotations

from typing import Any, Dict


async def session_cards(app: Any) -> Dict[str, dict]:
    from src.core.crosstalk import directory
    from src.core.mcp.protocol import BatchView

    cards = await directory.list_cards(BatchView(app.state.session_manager, app), include_remote=False,
                                       include_asleep=True)
    return {str(c["session_uuid"]): c for c in cards if c.get("session_uuid")}
