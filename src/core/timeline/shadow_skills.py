
from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

import structlog

from src.core.timeline import index_read, shadow_common
from src.core.timeline.reader_shadow import SHADOWS, KnownBugs, ReaderShadows
from src.core.timeline.shadow_worker import WORKER, ShadowWorker

logger = structlog.get_logger(__name__)

CONSUMER: str = "skill_fires"
KNOWN = KnownBugs()
EXCLUDE_BUILTIN = "builtin_command"
SKIP_PARTIAL, SKIP_UNMEASURED, SKIP_CAPPED = "old_partial", "old_unmeasured", "rows_capped"
SOURCE_SLASH = "slash"
OldFire = Tuple[int, str, str, Optional[str]]


def _key(line: int, name: str) -> str:
    return f"{line}:{name}"


def old_answer(fires: Iterable[OldFire]) -> Dict[str, Dict[str, Any]]:
    return {_key(off, skill): {"source": source, "time": at} for off, skill, source, at in fires}


def timeline_answer(rows: Sequence[Mapping[str, Any]], builtin: frozenset) -> Tuple[Dict[str, Dict[str, Any]], int]:
    answer: Dict[str, Dict[str, Any]] = {}
    left_out = 0
    for row in rows:
        if row["source"] == SOURCE_SLASH and row["name"] in builtin:
            left_out += 1
            continue
        answer.setdefault(_key(row["start_off"], row["name"]), {"source": row["source"], "time": row["t"]})
    return answer, left_out


def begin(path: Path, *, shadows: ReaderShadows = SHADOWS) -> Optional[int]:
    return shadow_common.begin(shadows, CONSUMER, path.stem, path)


def submit(path: Path, store: Any, scan_state: str, size: Optional[int], *, state_dir: Optional[Path] = None,
           shadows: ReaderShadows = SHADOWS, worker: ShadowWorker = WORKER) -> None:
    from src.core.skill_fires import scan  # noqa: PLC0415

    if size is None:
        return
    if scan_state == scan.STATE_PARTIAL:
        shadows.skip(CONSUMER, SKIP_PARTIAL)
    elif scan_state == scan.STATE_UNREADABLE:
        shadows.skip(CONSUMER, SKIP_UNMEASURED)
    else:
        shadow_common.hand_off(shadows, worker, CONSUMER, partial(observe, path, store, size, state_dir=state_dir, shadows=shadows))


def observe(path: Path, store: Any, size: int, *, state_dir: Optional[Path] = None, shadows: ReaderShadows = SHADOWS) -> None:
    from src.core.skill_fires.parse import BUILTIN_COMMANDS  # noqa: PLC0415

    try:
        if not shadows.enabled():
            return
        state, conv = shadow_common.state_dir_of(state_dir), path.stem
        if not shadow_common.at_rest(shadows, CONSUMER, conv, path, size, state):
            return
        rows = index_read.skill_fires(state, conv, include_inherited=True)
        old = old_answer(store.fires_before(str(path), size))
        if rows is None:
            shadows.skip(CONSUMER, shadow_common.SKIP_UNINDEXED)
        elif len(rows) >= index_read.MAX_CALL_ROWS:
            shadows.skip(CONSUMER, SKIP_CAPPED)
        elif not shadow_common.still_at(path, size):
            shadows.skip(CONSUMER, shadow_common.SKIP_MOVED)
        else:
            new, left_out = timeline_answer(rows, BUILTIN_COMMANDS)
            shadows.exclude(CONSUMER, EXCLUDE_BUILTIN, left_out)
            shadows.observe(CONSUMER, conv, old, new, KNOWN)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        logger.error("timeline_skills_shadow_bug", error=type(exc).__name__, exc_info=True)
