
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Mapping, Optional

from src.core.db_models import SESSION_LIFECYCLE_STOPPED
from src.core.project_directory import canonical_path
from src.core.session_sleep import is_asleep
from src.core.sessions.closed_time import closed_time
from src.core.sessions.recent_rows import cached_rows, closed_order


@dataclass(frozen=True)
class StoppedMatch:

    session_uuid: str
    title: str
    tmux_session: Optional[str]
    agent_type: Optional[str]
    last_seen: Optional[str]
    asleep: bool = False


def _same_title(a: Optional[str], b: Optional[str]) -> bool:
    left, right = (a or "").strip().casefold(), (b or "").strip().casefold()
    return bool(left) and left == right


def _canonical_or_none(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    try:
        return canonical_path(path)
    except (OSError, ValueError):
        return None


def match_stopped_rows(rows: Iterable[Mapping[str, Any]], working_dir: str, title: str) -> List[StoppedMatch]:
    wanted = _canonical_or_none(working_dir)
    if wanted is None or not (title or "").strip():
        return []
    found: List[StoppedMatch] = []
    for row in rows:
        if row.get("lifecycle") != SESSION_LIFECYCLE_STOPPED or row.get("archived_at"):
            continue
        if not _same_title(row.get("title"), title) or _canonical_or_none(row.get("working_dir")) != wanted:
            continue
        found.append(
            StoppedMatch(
                session_uuid=str(row["session_uuid"]),
                title=str(row.get("title") or ""),
                tmux_session=row.get("tmux_session"),
                agent_type=row.get("agent_type"),
                last_seen=closed_time(row)[0],
                asleep=is_asleep(row),
            )
        )
    return found


def stopped_same_title(db_path: Path, working_dir: str, title: str) -> List[StoppedMatch]:
    rows = cached_rows(db_path, False, False)
    return match_stopped_rows((row for row, _at, _basis in closed_order(rows, include_asleep=True)), working_dir, title)
