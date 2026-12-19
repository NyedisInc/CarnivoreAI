
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from typing import Callable, Dict, Optional, Sequence, Tuple

from src.core.background_work.measured import ProcessSnapshot
from src.core.stuck import constants as C

_OPERAND = re.compile(r"^(\d+(?:\.\d*)?|\.\d+)([smhd]?)$")
_UNIT_SECONDS: Dict[str, float] = {"": 1.0, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
_POLL_LOOP = re.compile(r"\b(while|until|for)\b.*\bsleep\b", re.S)


def parse_sleep_seconds(command: str) -> Optional[float]:
    parts = (command or "").split()
    if len(parts) < 2 or os.path.basename(parts[0]) != "sleep":
        return None
    total = 0.0
    for operand in parts[1:]:
        match = _OPERAND.match(operand)
        if match is None:
            return None
        total += float(match.group(1)) * _UNIT_SECONDS[match.group(2)]
    return total


def is_poll_loop(full_command: str) -> bool:
    return bool(_POLL_LOOP.search(full_command or ""))


def timer_window(
    snapshot: ProcessSnapshot, children: Sequence[int], full_command: str, *, start_of: Callable[[int], Optional[datetime]],
) -> Optional[Tuple[datetime, datetime]]:
    if len(children) != 1:
        return None
    seconds = parse_sleep_seconds(snapshot.commands.get(children[0], ""))
    started = start_of(children[0]) if seconds is not None else None
    if seconds is None or started is None or is_poll_loop(full_command):
        return None
    try:
        cover = min(timedelta(seconds=seconds), C.TIMER_MAX_COVER)
    except OverflowError:
        cover = C.TIMER_MAX_COVER
    return started, started + cover + C.TIMER_GRACE
