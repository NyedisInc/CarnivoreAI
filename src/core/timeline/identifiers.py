
from __future__ import annotations

import re
from typing import Any, Optional

from src.core.timeline.model import is_ident

AGENT_TOOLS = frozenset({"Agent", "Task"})
TIMER_TOOLS = ("ScheduleWakeup", "CronCreate", "CronDelete")
AGENT_ID_RE = re.compile(r"agentId:\s*([0-9A-Za-z]{6,40})")


def ident(value: Any) -> Optional[str]:
    return value if is_ident(value) else None
