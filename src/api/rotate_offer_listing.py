
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from src.api.subagent_listing import fresh_claude_observation
from src.core.hosts.ddl import LOCAL_HOST_KEY
from src.core.session_rotate.offer import observation_size, rotate_offered
from src.core.session_status import STATUS_DEAD
from src.models import SessionInfo


def mark_rotate_offer(session_manager: Any, infos: Iterable[Any]) -> None:
    watcher = getattr(session_manager, "_attention_watcher", None)
    now = datetime.now(timezone.utc)
    for info in infos:
        if not isinstance(info, SessionInfo):
            continue
        size = observation_size(fresh_claude_observation(watcher, info, now))
        info.rotate_offer = rotate_offered(
            family=info.agent_family, live=info.activity_status != STATUS_DEAD,
            remote=info.host_key != LOCAL_HOST_KEY, size=size)
        info.conversation_bytes = size if info.rotate_offer else None
