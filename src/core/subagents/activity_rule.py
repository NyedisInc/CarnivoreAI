
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

CLOCK_SKEW: timedelta = timedelta(seconds=2)

SILENT_AFTER: timedelta = timedelta(minutes=30)


def is_injected(record: Any) -> bool:
    if not isinstance(record, dict):
        return False
    kind = record.get("type")
    if kind == "assistant":
        return False
    if kind == "user":
        return record.get("isMeta") is True
    return True


def end_covers_activity(end_at: datetime, activity: datetime) -> bool:
    return end_at >= activity - CLOCK_SKEW


def is_silent(activity: datetime, now: datetime) -> bool:
    return now - activity > SILENT_AFTER
