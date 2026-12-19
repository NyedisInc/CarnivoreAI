
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, FrozenSet, List, Optional

import structlog

logger = structlog.get_logger(__name__)

ParkedVerdict = Optional[bool]
ParkedAlive = Callable[[str], ParkedVerdict]


@dataclass(frozen=True)
class AgentFacts:

    process_started_at: Optional[datetime] = None
    parked_alive: Optional[ParkedAlive] = None
    _failed: List[str] = field(default_factory=list, compare=False, repr=False)

    def verdict(self, agent: str) -> ParkedVerdict:
        if self.parked_alive is None:
            return None
        try:
            return self.parked_alive(agent)
        except Exception as exc:  # noqa: BLE001
            if not self._failed:
                self._failed.append(type(exc).__name__)
                logger.warning("timeline_parked_check_failed", error=type(exc).__name__)
            return None


def lazy_parked(read: Callable[[], Any]) -> ParkedAlive:
    taken: List[Optional[ParkedAlive]] = []

    def verdict(agent: str) -> ParkedVerdict:
        if not taken:
            taken.append(parked_verdicts(read()))
        check = taken[0]
        return None if check is None else check(agent)

    return verdict


def parked_verdicts(work: Any) -> Optional[ParkedAlive]:
    if work is None:
        return None
    live: FrozenSet[str] = frozenset(e.agent_id for e in work.entries if e.live)
    listed: FrozenSet[str] = frozenset(e.agent_id for e in work.entries)
    complete = len(work.entries) >= work.live + work.unmeasured

    def verdict(agent: str) -> ParkedVerdict:
        if agent in live:
            return True
        if agent in listed or not complete:
            return None
        return False

    return verdict
