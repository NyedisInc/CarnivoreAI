
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional


def stamp_project(row: Dict[str, Any], identity: Optional[Mapping[str, Any]]) -> None:
    row["project_id"] = identity.get("project_id") if identity else None
    row["project_name"] = identity.get("project_name") if identity else None
