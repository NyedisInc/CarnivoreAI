
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from .sessions import Session

RunOutcome = Literal["running", "exited", "stopped", "gone", "failed"]


class StartRunRequest(BaseModel):
    """``POST /runs``: one command to run in a hidden run terminal on this computer."""

    command: str = Field(..., min_length=1, max_length=16_000, description="the command, run by the login shell")
    working_dir: str = Field(..., min_length=1, max_length=4096, description="an existing folder on this computer")
    label: Optional[str] = Field(None, max_length=120, description="a short name the run log shows")


class RunInfo(BaseModel):
    """One run, as the run log holds it, plus whether a viewer can attach to its terminal right now.

    ``session_id`` is the run terminal's hidden registration, for ``/ws/terminal?session_id=``; it is never in any
    session list. ``session`` is that registration's record while it is attachable, so the terminal client's
    ``_unwrapSession`` accepts the body; None once the run is reaped. Times are epoch seconds.
    """

    id: str = Field(..., description="the run id, run_ plus 12 hex")
    started_by: str = Field(..., description="owner, or plugin:<id>")
    label: Optional[str] = None
    command: str
    working_dir: str
    computer: str = Field(..., description="the short host name of the computer it ran on")
    session_id: Optional[str] = None
    tmux_name: Optional[str] = None
    started_at: float
    ended_at: Optional[float] = None
    exit_code: Optional[int] = None
    outcome: RunOutcome
    output_tail: str = Field("", description="the last lines of output, ANSI stripped and secrets starred")
    attachable: bool = Field(False, description="a viewer can attach to its live terminal now")
    session: Optional[Session] = None
    closes_at: Optional[float] = Field(None, description="an ended run still on screen: when its pane is reaped and its panel closes")


class RunList(BaseModel):
    """``GET /runs``: the newest runs first."""

    runs: List[RunInfo]
