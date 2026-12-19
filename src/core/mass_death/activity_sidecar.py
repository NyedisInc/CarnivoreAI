
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Mapping

import structlog

from src.core.json_artifact import atomic_write_json
from src.core.session_journal_store import journal_dir

logger = structlog.get_logger()

FILE_NAME = "journal_activity.json"


def path_for(state_dir: Path) -> Path:
    return journal_dir(state_dir) / FILE_NAME


def load(state_dir: Path) -> Dict[str, Any]:
    path = path_for(state_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("journal_activity_unreadable", path=str(path), error=f"{type(exc).__name__}: {exc}")
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict) or not isinstance(data.get("last_pass_at"), str):
        logger.warning("journal_activity_malformed", path=str(path))
        return {}
    return data


def record(state_dir: Path, now_iso: str, journal_sessions: Mapping[str, Mapping[str, Any]]) -> bool:
    sessions = {
        key: {"was_working": e["was_working"], "at": e.get("was_working_at") or now_iso}
        for key, e in journal_sessions.items() if e.get("state") == "live" and e.get("was_working") is not None
    }
    return atomic_write_json(path_for(state_dir), {"last_pass_at": now_iso, "sessions": sessions},
                             log_event="journal_activity_write_failed")
