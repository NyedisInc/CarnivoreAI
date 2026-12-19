
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import FrozenSet, Mapping, Optional, Tuple


@dataclass(frozen=True)
class ShellFact:

    pid: int
    start: Optional[datetime]
    task_id: Optional[str]
    text: str
    output_at: Optional[datetime]
    owner: Optional[str] = None
    is_monitor: bool = False
    is_server: bool = False
    command_hash: str = ""
    follows_log: bool = False
    timer_start: Optional[datetime] = None
    timer_until: Optional[datetime] = None


@dataclass(frozen=True)
class ParkedFact:

    agent_id: str
    since: datetime
    description: Optional[str] = None
    pids: Tuple[int, ...] = ()


@dataclass(frozen=True)
class StalledFact:

    agent_id: str
    description: Optional[str]
    since: datetime


@dataclass(frozen=True)
class StuckInputs:

    now: datetime
    shells: Optional[Tuple[ShellFact, ...]] = None
    owner_state: Optional[Mapping[str, str]] = None
    parked: Optional[Tuple[ParkedFact, ...]] = None
    exempt_agents: FrozenSet[str] = frozenset()
    session_monitor: Optional[bool] = None
    registry_busy: Optional[bool] = None
    pane_unchanged_since: Optional[datetime] = None
    open_tool: Optional[Tuple[str, datetime]] = None
    codex_busy: Optional[bool] = None
    codex_output_at: Optional[datetime] = None
    stalled: Tuple[StalledFact, ...] = ()
    pane_digest: Optional[str] = None
    codex_rollout: Optional[str] = None
    leftover_tasks: Optional[FrozenSet[str]] = None
    allow: Tuple[str, ...] = field(default_factory=tuple)
