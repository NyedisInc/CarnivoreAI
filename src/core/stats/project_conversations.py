from __future__ import annotations

import sqlite3
from typing import Dict, List, Mapping, Optional, Set

import structlog

logger = structlog.get_logger()

PRIMARY_EDGE_KINDS = ("clear", "switch")

_SESSION_SQL = ("SELECT claude_session_uuid, project_id FROM sessions "
                "WHERE claude_session_uuid IS NOT NULL AND claude_session_uuid != ''")
_EDGE_SQL = ("SELECT e.parent_id, e.edge_kind, s.project_id FROM lineage_edges e "
             "JOIN sessions s ON s.session_uuid = e.child_id "
             "WHERE e.parent_type = 'conversation' AND e.child_type = 'session' AND e.link_basis = 'recorded'")


def _from_sessions(app_db: sqlite3.Connection, groups: Mapping[int, str]) -> Dict[str, Optional[str]]:
    found: Dict[str, Optional[str]] = {}
    for conversation, project_id in _rows(app_db, _SESSION_SQL, "session"):
        if isinstance(conversation, str):
            found[conversation] = groups.get(project_id)
    return found


def _from_edges(app_db: sqlite3.Connection, groups: Mapping[int, str]) -> Dict[str, Optional[str]]:
    tiers: Dict[str, Dict[int, Set[Optional[str]]]] = {}
    for conversation, kind, project_id in _rows(app_db, _EDGE_SQL, "lineage"):
        rank = 0 if kind in PRIMARY_EDGE_KINDS else 1
        tiers.setdefault(conversation, {}).setdefault(rank, set()).add(groups.get(project_id))
    found: Dict[str, Optional[str]] = {}
    for conversation, by_rank in tiers.items():
        best = by_rank[min(by_rank)]
        found[conversation] = next(iter(best)) if len(best) == 1 else None
    return found


def _rows(app_db: sqlite3.Connection, sql: str, name: str) -> List[tuple]:
    try:
        return list(app_db.execute(sql))
    except sqlite3.Error as exc:
        logger.debug("stats_project_conversations_source_unreadable", source=name, error=str(exc))
        return []


def conversation_groups(app_db: sqlite3.Connection, groups: Mapping[int, str]) -> Dict[str, Optional[str]]:
    placed = _from_edges(app_db, groups)
    placed.update(_from_sessions(app_db, groups))
    return placed
