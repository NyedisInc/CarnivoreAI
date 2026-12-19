
from __future__ import annotations

from typing import Any, Iterable, List, Optional

from src.core.attention.display import activity_hint_for, status_source_for, to_display
from src.core.session_status import STATUS_UNKNOWN, derive_read_state
from src.models import SessionInfo
from src.models.light_paint import LightPaint


def light_of(observation: Any, *, unread: bool) -> Optional[LightPaint]:
    held = getattr(observation, "light_verdict", None)
    if held is None:
        return None
    return LightPaint(
        activity_status=derive_read_state(to_display(held, unread=unread, tmux_status=STATUS_UNKNOWN), unread=unread),
        activity_hint=held.activity_hint or activity_hint_for(observation.evidence.registry),
        status_source=status_source_for(held))


def for_browser(infos: Iterable[Any], *, is_peer: bool = False) -> List[Any]:
    rows = list(infos)
    if is_peer:
        return rows
    return [i.model_copy(update={**i.light.model_dump(), "light": None}) if isinstance(i, SessionInfo) and i.light is not None else i
            for i in rows]
