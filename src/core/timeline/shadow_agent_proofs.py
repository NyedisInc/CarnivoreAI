
from __future__ import annotations

from datetime import timedelta
from typing import AbstractSet, Any, Dict, Mapping, Optional

from src.core.timeline import index, model

FIELD_END: str = "end"
OPEN: str = "open"
PARKED: str = "parked"
UNMEASURED: str = "unmeasured"
UNKNOWN_PREFIX: str = "unknown:"
BUG_FILE_MISSING, BUG_NEVER_RAN, BUG_REJECTED_END = "agent_file_missing", "agent_never_ran", "rejected_end_unread"
BUG_INLINE_UNLISTED, GAP_UNRECORDED = "inline_agent_unlisted", "unrecorded_launch"
EXCLUDE_PENDING: str = "launch_pending"


def unknown(reason: Optional[str]) -> str:
    return f"{UNKNOWN_PREFIX}{reason}"


def ended(status: Optional[str]) -> str:
    word = status or "done"
    return f"ended:{word if word in index.THREAD_END_STATUSES else index.STATUS_OTHER}"


NEVER_RAN_ENDS = frozenset({ended(model.STATUS_FAILED), ended(model.STATUS_CANCELLED)})
UNPAIRED_NEVER_RAN_ENDS = frozenset({ended(model.STATUS_STOPPED), ended(model.STATUS_ABANDONED)})
PAIR_WINDOW: timedelta = timedelta(seconds=5)
REJECTED_ENDS = NEVER_RAN_ENDS | {ended(model.STATUS_STOPPED)}


def end_covers_activity(ended_at: Any, activity: Any) -> bool:
    end = model.parse_time(ended_at)
    if end is None:
        return False
    seen = model.parse_time(activity)
    return seen is None or end >= seen - model.CLOCK_SKEW


def unlistable(timeline: Mapping[str, Mapping[str, Any]], on_disk: Optional[AbstractSet[str]]) -> Dict[str, str]:
    if on_disk is None:
        return {}
    out: Dict[str, str] = {}
    for name, row in timeline.items():
        agent, end = row.get("agent_id"), row[FIELD_END]
        if agent and agent not in on_disk:
            out[name] = BUG_FILE_MISSING
        elif not agent and end in NEVER_RAN_ENDS:
            out[name] = BUG_NEVER_RAN
        elif not agent and end in UNPAIRED_NEVER_RAN_ENDS:
            out[name] = BUG_NEVER_RAN
        elif not agent and end == ended("completed"):
            out[name] = BUG_INLINE_UNLISTED
    return out


def pair_unjoined(threads: Mapping[str, Mapping[str, Any]], olds: Mapping[str, Any]) -> Dict[str, str]:
    candidates = []
    for name, row in threads.items():
        began = model.parse_time(row.get("started_at"))
        for old, seen in olds.items():
            start = model.parse_time(seen)
            if began is not None and start is not None and -model.CLOCK_SKEW <= start - began <= PAIR_WINDOW:
                candidates.append((abs(start - began), name, old))
    out: Dict[str, str] = {}
    taken = set()
    for _gap, name, old in sorted(candidates):
        if name not in out and old not in taken:
            out[name] = old
            taken.add(old)
    return out


def rejected_unread(row: Mapping[str, Any], old_silent: bool, last_activity: Any) -> bool:
    return bool(old_silent and not row.get("agent_id") and row.get(FIELD_END) in REJECTED_ENDS and end_covers_activity(row.get("ended_at"), last_activity))


def pending_launch(row: Mapping[str, Any]) -> bool:
    return bool(row.get(FIELD_END) == OPEN and not row.get("agent_id") and not row.get("later_turn"))
