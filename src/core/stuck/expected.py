
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Set, Tuple

import structlog

from src.core.stuck import announced_store, constants as C
from src.core.stuck.expected_store import ExpectedMark, ExpectedStore, ExpectedStoreError
from src.core.stuck.model import StuckItem

logger = structlog.get_logger(__name__)


def _state_file() -> Path:
    from src.config import settings

    return Path(settings.get_state_dir()) / C.EXPECTED_DB_NAME


_STORE = ExpectedStore(_state_file)


def default_store() -> ExpectedStore:
    return _STORE


@dataclass(frozen=True)
class StuckSplit:

    active: Tuple[StuckItem, ...]
    expected: Tuple[StuckItem, ...] = ()
    readable: bool = True
    keyed: bool = True
    dormant: Tuple[ExpectedMark, ...] = ()


def fold_same_key(items: Sequence[StuckItem]) -> List[StuckItem]:
    folded: Dict[str, StuckItem] = {}
    for item in items:
        held = folded.get(item.key)
        if held is None:
            folded[item.key] = item
            continue
        starts = [t for t in (held.since, item.since) if t is not None]
        pids = tuple(dict.fromkeys(held.pids + item.pids))
        folded[item.key] = replace(held, pids=pids, since=min(starts) if starts else None)
    return list(folded.values())


def split_items(session_uuid: Optional[str], items: Sequence[StuckItem], *, store: Optional[ExpectedStore] = None,
                at: Optional[datetime] = None) -> StuckSplit:
    shown = fold_same_key(items)
    if not session_uuid:
        return StuckSplit(tuple(shown[: C.MAX_ITEMS]), keyed=False)
    held = store or _STORE
    marks = held.marks_for(session_uuid)
    if marks is None:
        return StuckSplit(tuple(shown[: C.MAX_ITEMS]), readable=False)
    active = [i for i in shown if i.key not in marks]
    expected = [i for i in shown if i.key in marks]
    if expected:
        held.touch(session_uuid, {i.key for i in expected}, at or datetime.now(timezone.utc))
    live = {i.key for i in shown}
    dormant = sorted((m for k, m in marks.items() if k not in live and m.kind in C.COMMAND_KINDS), key=lambda m: m.last_matched_at, reverse=True)
    return StuckSplit(tuple(active[: C.MAX_ITEMS]), tuple(expected[: C.MAX_ITEMS]), dormant=tuple(dormant[: C.MAX_ITEMS]))


def session_uuid_of(manager: Any, session_id: str) -> Optional[str]:
    try:
        tmux_name = getattr(manager._registry.sessions.get(session_id), "tmux_session", None)
        identity = manager._identity_for_live_name(tmux_name) if tmux_name else None
    except (AttributeError, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        logger.debug("stuck_expected_uuid_unreadable", error_type=type(exc).__name__)
        return None
    uuid = (identity or {}).get("session_uuid")
    return uuid if isinstance(uuid, str) and uuid else None


def expectation(manager: Any, session_id: str, key: str, *, store: Optional[ExpectedStore] = None) -> Optional[bool]:
    uuid = session_uuid_of(manager, session_id)
    if not uuid:
        return False
    marks = (store or _STORE).marks_for(uuid)
    return None if marks is None else key in marks


def is_expected(manager: Any, session_id: str, key: str, *, store: Optional[ExpectedStore] = None) -> bool:
    return bool(expectation(manager, session_id, key, store=store))


def known_session_uuids() -> Optional[Set[str]]:
    from src.config import settings
    from src.core.db_reuse.core_read import lend_for_state_dir

    conn = lend_for_state_dir(settings.get_state_dir)
    if conn is None:
        return None
    try:
        return {row[0] for row in conn.execute("SELECT session_uuid FROM sessions") if row[0]}
    except sqlite3.Error as exc:
        logger.warning("stuck_expected_prune_read_failed", error_type=type(exc).__name__)
        return None
    finally:
        conn.close()


def prune_missing_sessions(existing: Collection[str], *, store: Optional[ExpectedStore] = None) -> int:
    announced_store.default_store().prune_missing(existing)
    try:
        return (store or _STORE).prune_missing(existing)
    except ExpectedStoreError:
        return 0
