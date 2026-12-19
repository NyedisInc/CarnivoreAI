
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class StuckItemInfo(BaseModel):
    """One thing that looks stuck in a session. Advisory: nothing is stopped for it."""

    id: str = Field(default="", description="Opaque id of this item: what 'this is expected' takes, and what undoes it once marked.")
    kind: str = Field(description="leftover_shell, sleep_loop, long_shell, parked_wait, stalled_agent, frozen_pane, open_tool_call or codex_silent.")
    since: Optional[str] = Field(default=None, description="ISO 8601 UTC: when the stuck stretch began.")
    detail: str = Field(default="", description="One redacted line naming what is stuck; never a live duration.")
    pids: List[int] = Field(default_factory=list, description="Processes behind it, for the existing background stop routes.")


class SessionStuck(BaseModel):
    """GET /sessions/{id}/stuck: the same list plus whether it was measured."""

    measured: bool = Field(description="False when nothing about this session could be measured (then items is empty).")
    items: List[StuckItemInfo] = Field(default_factory=list)
    expected: List[StuckItemInfo] = Field(
        default_factory=list, description="Items the owner marked 'this is expected' (not in items); each id undoes its mark.")


class StuckExpectedRequest(BaseModel):
    """POST /sessions/{id}/stuck/expected: which stuck item the owner says is expected."""

    item_id: str = Field(min_length=1, max_length=64, description="The id of an item in the session's stuck list.")


class StuckAllow(BaseModel):
    """GET and PUT /stuck/allow: the owner's command patterns that are never marked stuck."""

    patterns: List[str] = Field(default_factory=list, max_length=50, description="Case-insensitive substrings of a command; * matches anything.")
