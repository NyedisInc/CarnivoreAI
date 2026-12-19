
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, List, Optional

from src.api.subagent_listing import fresh_claude_observation
from src.core.agent_families import DEFAULT_FAMILY
from src.core.attention.fresh_observation import fresh_observation
from src.core.attention.background_claims import (
    measurement_overrules_claims, standing_background_claims,
)
from src.core.attention.transcript_facts import FACTS_FOUND
from src.core.attention.usage_limit import active_usage_limit
from src.core.stuck.expected import StuckSplit, split_items
from src.core.stuck.expected_store import ExpectedMark
from src.core.stuck.model import StuckItem
from src.core.subagents.parked_work import describe_entry
from src.models import SessionInfo
from src.models.sessions import BackgroundProcessesInfo, LoginExpiredInfo, UsageLimitInfo
from src.models.stuck import StuckItemInfo


def _open_background_summary(evidence: Any) -> Optional[str]:
    count = standing_background_claims(evidence)
    if count <= 0:
        return None
    noun = "shell or monitor" if count == 1 else "shells or monitors"
    return "%d background %s started by this session, still running" % (count, noun)


def parked_summary_for(watcher: Any, info: Any, now: datetime) -> Optional[str]:
    observation = fresh_claude_observation(watcher, info, now)
    if observation is None:
        return None
    evidence = observation.evidence
    parked = getattr(evidence, "parked_work", None)
    if parked is not None and getattr(parked, "is_live", False) and parked.entries:
        return describe_entry(parked.entries[0], now=now)
    return _open_background_summary(evidence)


def stalled_agents_for(watcher: Any, info: Any, now: datetime) -> Optional[int]:
    observation = fresh_claude_observation(watcher, info, now)
    parked = getattr(observation.evidence, "parked_work", None) if observation is not None else None
    count = getattr(parked, "stalled", 0) or 0
    return count if count > 0 else None


def mark_parked_work(session_manager: Any, infos: Iterable[Any]) -> None:
    watcher = getattr(session_manager, "_attention_watcher", None)
    now = datetime.now(timezone.utc)
    for info in infos:
        if not isinstance(info, SessionInfo):
            continue
        info.parked_summary = parked_summary_for(watcher, info, now)
        info.stalled_agents = stalled_agents_for(watcher, info, now)
        info.background_open = background_open_for(watcher, info, now)
        info.background_processes = background_processes_for(watcher, info, now)
        info.usage_limit = usage_limit_for(watcher, info, now)
        info.login_expired = login_expired_for(watcher, info, now)
        view = stuck_view_for(watcher, info, now)
        info.stuck = None if view is None else stuck_wire(view.active)
        info.stuck_expected = stuck_expected_for(view)
        info.prompt_suggestion = prompt_suggestion_for(watcher, info, now)


def prompt_suggestion_for(watcher: Any, info: Any, now: datetime) -> Optional[str]:
    observation = fresh_claude_observation(watcher, info, now)
    return getattr(observation.evidence, "prompt_suggestion", None) if observation is not None else None


def background_open_for(watcher: Any, info: Any, now: datetime) -> Optional[int]:
    session = getattr(info, "session", None)
    family = getattr(info, "agent_family", None)
    if family is not None and family != DEFAULT_FAMILY:
        if watcher is None or session is None:
            return None
        observation = fresh_observation(watcher, session.id, now)
        if observation is None:
            return None
        measured = getattr(observation.evidence, "background_open", None)
        return int(measured) if measured is not None else None
    observation = fresh_claude_observation(watcher, info, now)
    if observation is None:
        return None
    evidence = observation.evidence
    if measurement_overrules_claims(evidence):
        return 0
    measured = getattr(evidence, "background_open", None)
    if measured is not None:
        return int(measured)
    facts = getattr(evidence, "transcript", None)
    if facts is None or getattr(facts, "verdict", None) != FACTS_FOUND:
        return None
    parked = getattr(evidence, "parked_work", None)
    live_parked = sum(1 for entry in getattr(parked, "entries", ()) or () if entry.live)
    return standing_background_claims(evidence) + live_parked


def usage_limit_for(watcher: Any, info: Any, now: datetime) -> Optional[UsageLimitInfo]:
    session = getattr(info, "session", None)
    if watcher is None or session is None:
        return None
    observation = watcher.observation_for(session.id, now=now)
    if observation is None or observation.stale:
        return None
    codex = getattr(observation.evidence, "codex", None)
    facts = codex.transcript if codex is not None else getattr(observation.evidence, "transcript", None)
    limit = active_usage_limit(getattr(facts, "usage_limit", None), now)
    if limit is None:
        return None
    return UsageLimitInfo(
        kind=limit.kind,
        resets_at=limit.resets_at.isoformat() if limit.resets_at else None,
        message=limit.message,
        since=limit.since.isoformat() if limit.since else None,
    )


def stuck_view_for(watcher: Any, info: Any, now: datetime) -> Optional[StuckSplit]:
    family = getattr(info, "agent_family", None)
    session = getattr(info, "session", None)
    if family is not None and family != DEFAULT_FAMILY:
        observation = fresh_observation(watcher, session.id, now) if watcher is not None and session is not None else None
    else:
        observation = fresh_claude_observation(watcher, info, now)
    items = getattr(observation.evidence, "stuck", None) if observation is not None else None
    if items is None:
        return None
    return split_items(getattr(info, "session_uuid", None), items, at=now)


def stuck_for(watcher: Any, info: Any, now: datetime) -> Optional[List[StuckItemInfo]]:
    view = stuck_view_for(watcher, info, now)
    return None if view is None else stuck_wire(view.active)


def stuck_wire(items: Iterable[StuckItem]) -> List[StuckItemInfo]:
    return [StuckItemInfo(**item.to_wire()) for item in items]


def dormant_wire(marks: Iterable[ExpectedMark]) -> List[StuckItemInfo]:
    return [StuckItemInfo(id=m.key, kind=m.kind, since=m.since, detail=m.detail, pids=[]) for m in marks]


def stuck_expected_for(view: Optional[StuckSplit]) -> Optional[int]:
    return len(view.expected) + len(view.dormant) if view is not None and view.readable and view.keyed else None


def login_expired_for(watcher: Any, info: Any, now: datetime) -> Optional[LoginExpiredInfo]:
    observation = fresh_claude_observation(watcher, info, now)
    hit = getattr(getattr(observation.evidence, "transcript", None), "login_expired", None) if observation is not None else None
    if hit is None:
        return None
    return LoginExpiredInfo(message=hit.message, since=hit.since.isoformat() if hit.since else None)


def background_processes_for(watcher: Any, info: Any, now: datetime) -> Optional[BackgroundProcessesInfo]:
    family = getattr(info, "agent_family", None)
    if family is not None and family != DEFAULT_FAMILY:
        session = getattr(info, "session", None)
        if watcher is None or session is None:
            return None
        observation = fresh_observation(watcher, session.id, now)
    else:
        observation = fresh_claude_observation(watcher, info, now)
    if observation is None:
        return None
    measure = getattr(observation.evidence, "background_process", None)
    if measure is None:
        return None
    leftovers = getattr(observation.evidence, "background_leftovers", None)
    return BackgroundProcessesInfo(
        state=measure.state, count=measure.count,
        leftover=None if leftovers is None else len(leftovers),
    )
