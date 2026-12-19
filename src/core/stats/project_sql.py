from __future__ import annotations

import sqlite3
from typing import Optional

from src.core.stats import project_groups
from src.core.stats.project_groups import ProjectGroups
from src.core.stats.store_port import StatsStoreLike
from src.models.stats import StatsFilters

KEY_FN = "stats_project_key"
GROUP_FN = "stats_project_group"
FILTER_SQL = f"(project=? OR {GROUP_FN}(project,conversation_id)=?)"


def install(db: sqlite3.Connection, groups: ProjectGroups) -> None:
    db.create_function(KEY_FN, 2, groups.effective_key, deterministic=True)
    db.create_function(GROUP_FN, 2, groups.group_of, deterministic=True)


def key_expr(groups: Optional[ProjectGroups], column: str = "project") -> str:
    return column if groups is None else f"{KEY_FN}({column},conversation_id)"


def groups_for_query(store: StatsStoreLike, group_by: Optional[str], filters: StatsFilters) -> Optional[ProjectGroups]:
    if group_by == "project" or filters.project is not None:
        return project_groups.groups_for(store)
    return None
