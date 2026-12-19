
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from typing import Any, Optional

import structlog

from src.core import db
from src.core.swarm import lead_audit

logger = structlog.get_logger()

BURST_COUNT = 3
WINDOW_S = 600.0
ALERT_PREFIX = "sessions.lead_lockdown_burst."
TITLE_KEY = "app_alert.sessions.lead_lockdown_burst.title"
DETAIL_KEY = "app_alert.sessions.lead_lockdown_burst.detail"
AUDIT_FAILED_PREFIX = "sessions.lead_lockdown_audit_failed."
AUDIT_FAILED_TITLE = "app_alert.sessions.lead_lockdown_audit_failed.title"
AUDIT_FAILED_DETAIL = "app_alert.sessions.lead_lockdown_audit_failed.detail"
CARD_PREFIX = "lockdown_burst:"


def crossed(session_row_id: Optional[int], at: float) -> bool:
    if session_row_id is None:
        return False
    try:
        return lead_audit.refused_since(session_row_id, at - WINDOW_S) == BURST_COUNT
    except (sqlite3.Error, OSError) as exc:
        logger.warning("lead_lockdown_burst_unreadable", error_type=type(exc).__name__)
        return False


def _thread_key(agent_id: Optional[int]) -> Optional[str]:
    from src.config import settings
    from src.core.swarm import store

    if agent_id is None:
        return None
    try:
        with closing(db.connect(db.db_path_for(settings.get_state_dir()), create=False)) as conn:
            agent = store.get_agent(conn, int(agent_id))
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError) as exc:
        logger.warning("lead_lockdown_burst_agent_unreadable", error_type=type(exc).__name__)
        return None
    return (agent or {}).get("thread_key") or None


def _alert(lead: Any, tmux_name: str, tool: str) -> None:
    from src.core.app_alerts import constants as AK
    from src.core.app_alerts import service

    key = ALERT_PREFIX + str(lead.agent_id if lead.agent_id is not None else tmux_name)
    service.raise_alert(key, source="sessions", severity=AK.SEV_WARN, title_key=TITLE_KEY, detail_key=DETAIL_KEY,
                        params={"session": tmux_name, "tool": tool, "count": BURST_COUNT, "rank": str(lead.rank or "")},
                        sticky=True, auto_resolve=False)


def audit_failed(tmux_name: str, tool: str, outcome: str) -> None:
    from src.core.app_alerts import constants as AK
    from src.core.app_alerts import service

    service.raise_alert(AUDIT_FAILED_PREFIX + (tmux_name or "unknown"), source="sessions", severity=AK.SEV_ERROR,
                        title_key=AUDIT_FAILED_TITLE, detail_key=AUDIT_FAILED_DETAIL,
                        params={"session": tmux_name, "tool": tool, "ran": "yes" if outcome != lead_audit.REFUSED else "no"},
                        sticky=True, auto_resolve=False)


async def announce(lead: Any, tmux_name: str, tool: str, at: float) -> None:
    from src.core.swarm import thread_port

    await asyncio.to_thread(_alert, lead, tmux_name, tool)
    port = thread_port.get()
    thread = await asyncio.to_thread(_thread_key, lead.agent_id) if port is not None else None
    if port is None or thread is None:
        return
    text = (f"{BURST_COUNT} calls refused by the lead lockdown in {int(WINDOW_S // 60)} minutes, the last one {tool}. "
            "A lead plans, makes and deals cards and spawns children; work that runs code goes to a child (swarm_spawn).")
    try:
        await port.post_card(thread, "info", "lockdown refusals", text, f"{CARD_PREFIX}{lead.agent_id}:{int(at)}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("lead_lockdown_burst_card_failed", agent_id=lead.agent_id, error_type=type(exc).__name__)
