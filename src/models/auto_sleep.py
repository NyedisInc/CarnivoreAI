
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class SleepHoldInfo(BaseModel):
    """Why a session is kept awake because something of its is scheduled or running.

    Joe (ccsliinc), 2026-10-01: a live timer, a running subagent or an open
    background shell keeps a session from auto-sleeping, coffee cup or not,
    because sleeping kills what lives inside its claude.
    """

    reasons: List[str] = Field(
        default_factory=list,
        description="timers | subagents | background | parked | unmeasured, one or more",
    )
    text: str = Field("", description="one plain sentence, e.g. 'kept awake: 2 live timers, next 18:52'")


VERDICT_CODES = (
    "not_agent", "status_unmeasured", "not_idle", "shell_running", "unread", "idle_waiting", "open_in_window",
    "layout_open", "keep_awake_list", "project_lead", "no_conversation", "cannot_sleep", "swarm_pending", "work_running",
    "work_unmeasured", "listening", "ports_unmeasured", "no_record", "due",
)


class SleepVerdict(BaseModel):
    """What the last auto-sleep pass decided for one live session, as a stable code plus the facts to say it in words.

    NOTHING IN IT TICKS: ``idle_since`` and ``threshold_minutes`` are sent and the client counts the minutes, so a pushed
    listing delta only changes when the verdict itself does.
    """

    code: str = Field(..., description="one of VERDICT_CODES")
    idle_since: Optional[datetime] = Field(None, description="when the idle clock started (idle_waiting, due)")
    threshold_minutes: Optional[int] = Field(None, description="idle minutes needed (idle_waiting, due)")
    reasons: List[str] = Field(default_factory=list, description="work_running: timers | subagents | background | parked")
    detail: Optional[str] = Field(None, description="a plain fact behind the code, e.g. why ports could not be checked")


class SleepHoldEntry(SleepHoldInfo):

    session: str = Field(..., description="tmux name of the session kept awake")


class SleepVerdictEntry(SleepVerdict):

    session: str = Field(..., description="tmux name of the session")


class AutoSleepState(BaseModel):
    """The auto-sleep settings and who is kept awake, as every surface reads them."""

    enabled: bool = Field(..., description="whether idle agent sessions are put to sleep")
    idle_minutes: int = Field(
        ..., description="minutes a session must read idle, continuously, before it is slept"
    )
    unread_blocks_sleep: bool = Field(
        False,
        description=(
            "true keeps a session with the unread mark awake; false lets it sleep "
            "after unread_idle_minutes of idle, keeping its unread mark"
        ),
    )
    unread_idle_minutes: int = Field(
        60,
        description="idle minutes an unread session needs before it is slept; used only when unread_blocks_sleep is false",
    )
    leads_sleep: bool = Field(
        True,
        description="true (the default) lets a project lead sleep by the normal idle rules; false keeps every lead awake. A keep-awake session never sleeps either way",
    )
    min_idle_minutes: int = Field(..., description="the smallest idle_minutes accepted")
    max_idle_minutes: int = Field(..., description="the largest idle_minutes accepted")
    keep_awake: List[str] = Field(
        default_factory=list,
        description=(
            "tmux names of the live, undeleted sessions whose keep-awake flag is on, "
            "resolved from the stored session uuids at read time"
        ),
    )
    keep_awake_session_uuids: List[str] = Field(
        default_factory=list, description="the stored keep-awake list, by durable session uuid"
    )
    holding: List[SleepHoldEntry] = Field(
        default_factory=list,
        description=(
            "sessions the last auto-sleep pass kept awake because a timer, "
            "subagent or background shell is live (or could not be measured), "
            "each with the reason; only sessions idle long enough to be slept appear"
        ),
    )
    verdicts: List[SleepVerdictEntry] = Field(
        default_factory=list,
        description="why each live agent session is still awake, from the last pass (code plus facts, nothing that ticks)",
    )
    mac_awake: bool = Field(
        ...,
        description=(
            "whether this server currently holds a macOS idle-sleep assertion "
            "(issue #617); true while any session has keep-awake on and the "
            "caffeinate child is running, false otherwise or when caffeinate "
            "is unavailable on this build; on Linux true only when sleep itself is blocked (state held)"
        ),
    )
    mac_awake_state: str = Field(
        default="off",
        description=(
            "the idle-sleep assertion measured now (issue #3436): held (sleep blocked), partial (idle only, the "
            "sleep block was refused), unavailable (wanted, nothing held) or off (nobody wants it)"
        ),
    )
    mac_awake_reason: Optional[str] = Field(
        default=None,
        description="plain reason when mac_awake_state is partial or unavailable, else null",
    )


class AutoSleepWrite(BaseModel):
    """Body of ``PUT /auto-sleep``. An omitted field is left unchanged."""

    model_config = ConfigDict(extra="forbid")

    enabled: Optional[bool] = None
    idle_minutes: Optional[int] = None
    unread_blocks_sleep: Optional[bool] = None
    unread_idle_minutes: Optional[int] = None
    leads_sleep: Optional[bool] = None


class KeepAwakeWrite(BaseModel):
    """Body of ``PUT /auto-sleep/keep-awake``: name the session ONE way.

    ``session_uuid`` is the durable key and is what is stored; ``tmux_name``
    is resolved to one (the live row carrying that name, else the newest),
    because the surfaces that draw the toggle hold a tmux name.
    """

    model_config = ConfigDict(extra="forbid")

    keep_awake: bool
    session_uuid: Optional[str] = None
    tmux_name: Optional[str] = None
