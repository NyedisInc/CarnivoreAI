
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional

import structlog

from src.core.attention.display import to_display
from src.core.attention.registry_record import REG_BUSY, REG_OK
from src.core.session_status import STATUS_WORKING, STATUS_WORKING_SUBAGENT

logger = structlog.get_logger()

WORKING_STATUSES = (STATUS_WORKING, STATUS_WORKING_SUBAGENT)


@dataclass(frozen=True)
class WorkingSession:

    name: str
    conversation: str
    working_since: float


def _name_for(app_state: Any, session_id: str, observation: Any) -> str:
    try:
        session = app_state.services.registry.get_session(session_id)
    except (AttributeError, KeyError) as exc:
        logger.debug("backup_health_session_name_unreadable", error_type=type(exc).__name__)
        session = None
    identity = getattr(observation.evidence, "identity", None)
    return str(getattr(session, "tmux_session", None) or getattr(identity, "tmux_name", None) or session_id)


def _working_since(observation: Any) -> Optional[tuple]:
    if observation is None or observation.stale:
        return None
    if to_display(observation.verdict, unread=False, tmux_status="running") not in WORKING_STATUSES:
        return None
    registry = observation.evidence.registry
    stamp = registry.status_updated_at
    if registry.verdict != REG_OK or registry.status != REG_BUSY or not registry.session_uuid or stamp is None:
        return None
    return registry.session_uuid, stamp.timestamp()


def working_sessions(app_state: Any) -> List[WorkingSession]:
    watcher = getattr(app_state, "attention_watcher", None)
    if watcher is None:
        return []
    found: List[WorkingSession] = []
    for session_id in watcher.observed_session_ids():
        observation = watcher.observation_for(session_id)
        measured = _working_since(observation)
        if measured is not None:
            found.append(WorkingSession(_name_for(app_state, session_id, observation), measured[0], measured[1]))
    return found
