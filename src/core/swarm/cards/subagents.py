
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

import structlog

from src.api.subagent_listing import mark_subagents
from src.core import single_flight

logger = structlog.get_logger(__name__)


async def running(app_state: Any, team: Sequence[Mapping[str, Any]]) -> List[str]:
    manager = getattr(app_state, "session_manager", None)
    if manager is None or not any(a.get("session_row_id") is not None for a in team):
        return []
    try:
        flight = single_flight.flight_on(manager, single_flight.SESSION_LIST_FLIGHT_ATTR, single_flight.SESSION_LIST_FLIGHT_NAME)
        infos = await flight.run(manager.list_session_infos)
        mark_subagents(manager, infos)
    except Exception as exc:  # noqa: BLE001
        logger.warning("card_deal_subagents_unread", error_type=type(exc).__name__)
        return []
    counts: Dict[int, int] = {}
    for info in infos:
        n, row = getattr(info, "subagents_running", None), getattr(info, "session_row_id", None)
        if row is not None and isinstance(n, int) and n > 0:
            counts[row] = n
    return [f"{a['display_name']} (agent {a['id']}): {counts[a['session_row_id']]}" for a in team if counts.get(a.get("session_row_id"), 0) > 0]
