
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

import structlog

from src.core.json_artifact import atomic_write_json, read_json_object

logger = structlog.get_logger()

MARKER_DIRNAME: str = "remote-control"
MARKER_FILENAME: str = "pending-connect.json"


def marker_path() -> Optional[Path]:
    try:
        from src.config import settings  # noqa: PLC0415

        return Path(settings.get_state_dir()) / MARKER_DIRNAME / MARKER_FILENAME
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError) as exc:
        logger.debug("rc_marker_state_dir_unresolved", error=str(exc))
        return None


def read_entries(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    target = path or marker_path()
    document = read_json_object(target, log_event="rc_marker_unreadable") if target is not None else None
    sessions = document.get("sessions") if isinstance(document, dict) else None
    if not isinstance(sessions, dict):
        return {}
    return {sid: entry for sid, entry in sessions.items() if isinstance(sid, str) and isinstance(entry, dict)}


def write_entries(entries: Dict[str, Dict[str, Any]], path: Optional[Path] = None) -> bool:
    target = path or marker_path()
    if target is None:
        return False
    return atomic_write_json(target, {"sessions": entries}, log_event="rc_marker_write_failed")
