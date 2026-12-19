
from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

import structlog

from src.core.timeline import index_read, shadow_common
from src.core.timeline.reader_shadow import SHADOWS, Answer, KnownBugs, ReaderShadows
from src.core.timeline.shadow_worker import WORKER, ShadowWorker

logger = structlog.get_logger(__name__)

CONSUMER: str = "timers"
FIELD_CALLS, FIELD_ANSWERED, FIELD_FAILED = "calls", "answered", "failed"
KNOWN = KnownBugs()
EXCLUDE_SLEEP, EXCLUDE_TRIMMED, EXCLUDE_CAPPED = "sleep_shell", "wakeups_trimmed", "call_rows_capped"
EXCLUDE_NOT_READY: str = "old_not_ready"
EXCLUDED_FIELDS: Mapping[str, str] = {
    "input": "delaySeconds, cron, prompt: call text, which the index does not keep",
    "result": "scheduledFor, id, humanSchedule: toolUseResult text and ids, which the index does not keep (only whether the call succeeded)",
    "last_turn_start": "the newest fire time: a fired wakeup is a harness_prompt of shape other, which any harness free text shares (34 in 150 "
                       "conversations with no timer call), and the newest turn start is not the newest harness_prompt or turn row (54 of 60 agree)",
    "status": "live, fired, lost, cancelled and the rest read the turn start, a clock and the claude process",
    "next_fire": "derived from the status and a clock",
    "sleep_shell": "needs the Bash command text; counted as an excluded row",
}


def _legacy() -> Tuple[str, int]:
    from src.core.timers.contract import TOOL_WAKEUP  # noqa: PLC0415
    from src.core.timers.index import MAX_WAKEUPS  # noqa: PLC0415

    return TOOL_WAKEUP, MAX_WAKEUPS


def _openable(path: Path) -> bool:
    try:
        with path.open("rb"):
            return True
    except OSError:
        return False


def _tally(rows: Sequence[Tuple[str, bool, bool]]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for tool, answered, failed in rows:
        stats = out.setdefault(tool, {FIELD_CALLS: 0, FIELD_ANSWERED: 0, FIELD_FAILED: 0})
        stats[FIELD_CALLS] += 1
        stats[FIELD_ANSWERED] += int(answered)
        stats[FIELD_FAILED] += int(failed)
    return out


def old_stats(index: Any) -> Tuple[Dict[str, Dict[str, int]], int]:
    return _tally([(call.tool, bool(call.answered), isinstance(call.result, str)) for call in index.calls]), len(index.sleeps)


def timeline_stats(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, int]]:
    return _tally([(row["tool"], row["ok"] is not None, row["ok"] is False) for row in rows])


def answer_of(stats: Mapping[str, Mapping[str, int]], trimmed_tool: Optional[str] = None) -> Dict[str, Dict[str, int]]:
    return {tool: dict(fields) for tool, fields in stats.items() if fields.get(FIELD_CALLS, 0) > 0 and tool != trimmed_tool}


def compare(shadows: ReaderShadows, conv: str, old: Mapping[str, Mapping[str, int]], sleeps: int, rows: Sequence[Mapping[str, Any]], *,
            wakeup_tool: str, wakeup_cap: int, row_limit: int = index_read.MAX_CALL_ROWS) -> None:
    shadows.exclude(CONSUMER, EXCLUDE_SLEEP, sleeps)
    if len(rows) >= row_limit:
        shadows.exclude(CONSUMER, EXCLUDE_CAPPED)
        return
    trimmed = wakeup_tool if old.get(wakeup_tool, {}).get(FIELD_CALLS, 0) >= wakeup_cap else None
    if trimmed is not None:
        shadows.exclude(CONSUMER, EXCLUDE_TRIMMED)
    shadows.observe(CONSUMER, conv, answer_of(old, trimmed), answer_of(timeline_stats(rows), trimmed), KNOWN)


def begin(conv: str, path: Path, *, shadows: ReaderShadows = SHADOWS) -> Optional[int]:
    return shadow_common.begin(shadows, CONSUMER, conv, path)


def submit(conv: str, path: Path, index: Any, size: Optional[int], *, state_dir: Optional[Path] = None,
           shadows: ReaderShadows = SHADOWS, worker: ShadowWorker = WORKER) -> None:
    if size is None:
        return
    if index is None:
        shadows.exclude(CONSUMER, EXCLUDE_NOT_READY if _openable(path) else shadow_common.EXCLUDE_UNREADABLE)
        return
    stats, sleeps = old_stats(index)
    shadow_common.hand_off(shadows, worker, CONSUMER, partial(observe, conv, path, stats, sleeps, size, state_dir=state_dir, shadows=shadows))


def observe(conv: str, path: Path, calls: Answer, sleeps: int, size: int, *, state_dir: Optional[Path] = None,
            shadows: ReaderShadows = SHADOWS) -> None:
    try:
        if not shadows.enabled():
            return
        state = shadow_common.state_dir_of(state_dir)
        if not shadow_common.at_rest(shadows, CONSUMER, conv, path, size, state):
            return
        wakeup, cap = _legacy()
        rows = index_read.timer_calls(state, conv, include_inherited=True)
        if rows is None:
            shadows.skip(CONSUMER, shadow_common.SKIP_UNINDEXED)
        elif not shadow_common.still_at(path, size):
            shadows.skip(CONSUMER, shadow_common.SKIP_MOVED)
        else:
            compare(shadows, conv, calls, sleeps, rows, wakeup_tool=wakeup, wakeup_cap=cap)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        logger.error("timeline_timers_shadow_bug", error=type(exc).__name__, exc_info=True)
