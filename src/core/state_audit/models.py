
from __future__ import annotations

from typing import List

from pydantic import BaseModel


class StateAuditRow(BaseModel):
    """One counted shape. Fields: state, reason, tier, family (as the watcher reported them); count (observations, two seconds apart)."""

    state: str
    reason: str
    tier: str
    family: str
    count: int


class StateAuditDay(BaseModel):
    """One UTC day. Fields: day (ISO date); rows (most frequent shape first)."""

    day: str
    rows: List[StateAuditRow]


class OpenUnknownRow(BaseModel):
    """A session on ``unknown`` right now. Fields: session_id, reason, tier, family, seconds (how long this run has lasted)."""

    session_id: str
    reason: str
    tier: str
    family: str
    seconds: float


class StateAuditReport(BaseModel):
    """The route's whole answer. Fields: available (a watcher with an audit runs), days (newest first), open_unknown."""

    available: bool
    days: List[StateAuditDay]
    open_unknown: List[OpenUnknownRow]
