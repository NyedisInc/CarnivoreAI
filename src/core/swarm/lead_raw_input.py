
from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import structlog

logger = structlog.get_logger()

WINDOW_S = 120.0
FIRST_LOOKBACK_S = 30.0
DENY_COMMANDS = frozenset({"/hooks", "/permissions", "/agents", "/memory", "/add-dir", "/config", "/mcp", "/export", "/plugin"})
ROUTED_FIRST = ("!", "#", "/")
RULE, TOOL, DETECTED = "raw_tmux_input", "raw_tmux", "detected"
ALERT_PREFIX = "sessions.lead_raw_input."
TITLE_KEY = "app_alert.sessions.lead_raw_input.title"
DETAIL_KEY = "app_alert.sessions.lead_raw_input.detail"
KIND_SHELL, KIND_COMMAND = "shell command", "settings command"

_lock = threading.Lock()
_routed: Dict[str, float] = {}
_cursor: Dict[int, Tuple[str, int]] = {}
_inflight: set = set()
_tasks: set = set()


def note_routed(tmux_name: Optional[str], text: Any) -> None:
    if not tmux_name or not isinstance(text, str) or text.lstrip()[:1] not in ROUTED_FIRST:
        return
    now = time.time()
    with _lock:
        for name in [n for n, at in _routed.items() if now - at > WINDOW_S]:
            del _routed[name]
        _routed[str(tmux_name)] = now


def reset() -> None:
    with _lock:
        _routed.clear()
    _cursor.clear()
    _inflight.clear()


def flagged_kind(record: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    if record.get("isSidechain") is True or record.get("isMeta") is True:
        return None
    if record.get("type") == "system" and record.get("subtype") == "local_command":
        content = record.get("content")
    elif record.get("type") == "user":
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
    else:
        return None
    if not isinstance(content, str):
        return None
    text = content.lstrip()
    if text.startswith("<bash-input>"):
        return KIND_SHELL, content
    if text.startswith("<command-name>"):
        name = text[len("<command-name>"):].split("<", 1)[0].strip().split(" ", 1)[0]
        return (KIND_COMMAND, content) if name in DENY_COMMANDS else None
    return None


def _record_at(record: Dict[str, Any]) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(record.get("timestamp")))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _routed_recently(tmux_name: str, agent_id: Optional[int], now: float) -> bool:
    from src.core.pack.reserve import session_demote
    from src.core.swarm import lead_audit

    with _lock:
        stamp = _routed.get(tmux_name)
    if stamp is not None and now - stamp <= WINDOW_S:
        return True
    age = session_demote.input_age(tmux_name)
    if age is not None and age <= WINDOW_S:
        return True
    return agent_id is not None and lead_audit.typed_into(agent_id, since=now - WINDOW_S)


def _transcript(session_row_id: Optional[int]) -> Optional[str]:
    import sqlite3
    from contextlib import closing

    from src.config import settings
    from src.core import db
    from src.core.session_token_usage.claude_reader import locate_transcript

    if session_row_id is None:
        return None
    try:
        with closing(db.connect(db.db_path_for(settings.get_state_dir()), create=False)) as conn:
            row = conn.execute("SELECT claude_session_uuid, working_dir FROM sessions WHERE id = ?", (session_row_id,)).fetchone()
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError):
        return None
    if row is None or not row[0]:
        return None
    found = locate_transcript(str(row[0]), working_dir=row[1]).path
    return str(found) if found else None


def _new_records(agent_id: int, path: str, prompt_at: Optional[datetime]) -> List[Dict[str, Any]]:
    from src.core.claude_title_sync import TAIL_READ_OK, read_tail_records

    seen = _cursor.get(agent_id)
    offset = seen[1] if seen and seen[0] == path else 0
    read = read_tail_records(path, from_offset=offset)
    if read.status != TAIL_READ_OK:
        return []
    _cursor[agent_id] = (path, read.file_size)
    if seen and seen[0] == path:
        return list(read.records)
    floor = (prompt_at - timedelta(seconds=FIRST_LOOKBACK_S)) if prompt_at else None
    return [r for r in read.records if floor is None or ((_record_at(r) or floor) >= floor)]


def _alert(lead: Any, kind: str, tmux_name: str) -> None:
    from src.core.app_alerts import constants as AK
    from src.core.app_alerts import service

    key = ALERT_PREFIX + str(lead.agent_id if lead.agent_id is not None else tmux_name)
    service.raise_alert(key, source="sessions", severity=AK.SEV_ERROR, title_key=TITLE_KEY, detail_key=DETAIL_KEY,
                        params={"session": tmux_name, "kind": kind, "rank": str(lead.rank or "")}, sticky=True, auto_resolve=False)


def check(agent_id: int, tmux_name: str, prompt_at: Optional[datetime]) -> int:
    from src.core.swarm import lead_identity, lead_tools
    from src.core.swarm.lead_identity import UNKNOWN, UPPER_RANKS

    lead = lead_identity.resolve_pane(tmux_name, ())
    if lead.rank not in UPPER_RANKS and lead.rank != UNKNOWN:
        _cursor.pop(agent_id, None)
        return 0
    if lead_tools.mode_for(lead.rank, lead_tools._modes()) == lead_tools.OFF:
        return 0
    path = _transcript(lead.session_row_id)
    if path is None:
        return 0
    found = [f for f in (flagged_kind(r) for r in _new_records(agent_id, path, prompt_at)) if f is not None]
    if not found or _routed_recently(tmux_name, lead.agent_id, time.time()):
        return 0
    pane = SimpleNamespace(current_session_id=tmux_name, session_id=tmux_name, tmux_name=tmux_name)
    for kind, text in found:
        lead_tools._audit(pane, lead, TOOL, TOOL, {"kind": kind, "text": text}, RULE, DETECTED)
        logger.warning("lead_lockdown_raw_input", agent_id=lead.agent_id, rank=lead.rank, kind=kind)
    _alert(lead, found[-1][0], tmux_name)
    return len(found)


def on_reading(agent_id: int, tmux_name: str, observation: Any) -> None:
    prompt_at = getattr(observation, "new_user_prompt_at", None)
    if prompt_at is None or agent_id in _inflight:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def run() -> None:
        try:
            await asyncio.to_thread(check, agent_id, tmux_name, prompt_at)
        except Exception as exc:  # noqa: BLE001
            logger.warning("lead_raw_input_check_failed", agent_id=agent_id, error_type=type(exc).__name__, error=str(exc)[:300])
        finally:
            _inflight.discard(agent_id)

    _inflight.add(agent_id)
    task = loop.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
