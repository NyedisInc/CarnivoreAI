
from __future__ import annotations

from datetime import datetime, timezone
from typing import NamedTuple, Optional, Tuple

from src.core.timeline.model import parse_time

EARLIEST = datetime.min.replace(tzinfo=timezone.utc)
Place = Tuple[int, str, str]
CopyKey = Tuple[Optional[str], str, int]
NOWHERE: Place = (2, "", "")

class Run(NamedTuple):

    rowid: int
    file_id: int
    task: str
    tool_use: Optional[str]
    agent: Optional[str]
    start_off: int
    started: Optional[datetime]
    place: Place = NOWHERE


class End(NamedTuple):

    file_id: int
    end_off: int
    key: Optional[str]
    tool_use: Optional[str]
    t: Optional[str]
    status: str
    parked: bool
    scope: int
    place: Place = NOWHERE


class Resolved(NamedTuple):

    end_file: Optional[int]
    end_off: Optional[int]
    ended_at: Optional[str]
    status: str
    parked: bool
    agent: Optional[str]



def when(stamp: Optional[str]) -> Optional[datetime]:
    return parse_time(stamp)
