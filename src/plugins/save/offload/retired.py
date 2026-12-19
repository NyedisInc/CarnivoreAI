
from __future__ import annotations

from typing import Dict, FrozenSet, Iterable, List, Optional

from src.plugins.save.offload import constants as C
from src.plugins.sdk.session_chains import RunningScan, SessionFacts

LIFECYCLE_RUNNING = "running"
LIFECYCLE_STOPPED = "stopped"
HOST_LOCAL = "local"


def judged_here(facts: SessionFacts) -> bool:
    return facts.lifecycle == LIFECYCLE_RUNNING and facts.host_key == HOST_LOCAL and not facts.asleep


def measured_current(facts: SessionFacts, running: RunningScan) -> Optional[str]:
    if not facts.tmux_name or not facts.claude_session_uuid:
        return None
    seen = running.current_by_tmux.get(facts.tmux_name)
    return seen if seen == facts.claude_session_uuid else None


class LiveRule:

    def __init__(self, sessions: Iterable[SessionFacts], running: RunningScan) -> None:
        rows = list(sessions)
        self._resume_targets: FrozenSet[str] = frozenset(s.claude_session_uuid for s in rows if s.claude_session_uuid)
        self._current: Dict[str, Optional[str]] = {s.session_uuid: measured_current(s, running) for s in rows if judged_here(s)}

    def current_of(self, session_uuid: str) -> Optional[str]:
        return self._current.get(session_uuid)

    def reasons(self, conversation_id: str, facts: SessionFacts) -> List[str]:
        current = self._current.get(facts.session_uuid)
        if current is None:
            return [C.REASON_LIVE]
        if conversation_id == current or conversation_id in self._resume_targets:
            return [C.REASON_CURRENT]
        return []
