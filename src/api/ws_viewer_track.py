
from __future__ import annotations

import re
from typing import Any, Optional

from src.api import size_master
from src.core.terminal_viewers.device import parse_user_agent
from src.core.terminal_viewers.tracker import TRACKER, Viewer
from src.core.ui_preferences.constants import DEVICE_ID_PATTERN

DEVICE_ID_QUERY_PARAM = "device_id"
_DEVICE_ID = re.compile(DEVICE_ID_PATTERN)


def viewer_for(websocket: Any, can_type: bool) -> Viewer:
    device = websocket.query_params.get(DEVICE_ID_QUERY_PARAM)
    grant = websocket.scope.get("peer_grant")
    return Viewer(
        client_id=size_master.client_id_from_query(websocket.query_params),
        device_id=device if isinstance(device, str) and _DEVICE_ID.match(device) else None,
        info=parse_user_agent(websocket.headers.get("user-agent")),
        peer_label=getattr(grant, "label", None) if grant is not None else None,
        phone_link=bool(websocket.scope.get("via_link")),
        can_type=can_type,
    )


def attached(websocket: Any, session_id: Optional[str], can_type: bool) -> None:
    if session_id:
        TRACKER.register(session_id, websocket, viewer_for(websocket, can_type))


def typed(websocket: Any, session_id: Optional[str]) -> None:
    if session_id:
        TRACKER.note_input(session_id, websocket)


def left(websocket: Any, session_id: Optional[str]) -> None:
    if session_id:
        TRACKER.unregister(session_id, websocket)
