
from __future__ import annotations

import asyncio
import re
import sqlite3
from types import SimpleNamespace
from typing import Any, Optional

import structlog

from src.core import db
from src.core.swarm import lead_audit, lead_identity, lead_tools
from src.core.swarm.lead_identity import UNKNOWN, UPPER_RANKS, Lead

logger = structlog.get_logger()

TYPING_TOOLS = frozenset({"session_send_keys", "session_send_message", "session_send_and_wait",
                          "session_dialog_answer", "session_dialog_questions_answer"})
SHELL_ESCAPES = ("!", "#")
SLASH = "/"
_RECONNECT = re.compile(r"/mcp reconnect [A-Za-z0-9_.@-]+")
PASTE_CODE = "lead_shell_escape"
TYPING_RULE, ESCAPE_RULE, SLASH_RULE = "typing_into_lead", "shell_escape", "slash_command"
_RANK_WORDS = {"alpha": "SysOp", "company": "a company agent", "project": "a project lead", UNKNOWN: "a lead"}


def escapes(text: Any) -> bool:
    return isinstance(text, str) and text.lstrip()[:1] in SHELL_ESCAPES


def paste_guarded(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    body = text.strip()
    return escapes(body) or (body[:1] == SLASH and _RECONNECT.fullmatch(body) is None)


def _guarded(rank: Optional[str]) -> bool:
    return rank in UPPER_RANKS or rank == UNKNOWN


def _outcome(rank: str) -> Optional[str]:
    mode = lead_tools.mode_for(rank, lead_tools._modes())
    if mode == lead_tools.OFF:
        return None
    return lead_audit.REFUSED if mode == lead_tools.ENFORCE else lead_audit.WOULD_REFUSE


async def _target_lead(manager: Any, args: dict, name: str) -> Optional[Lead]:
    from src.core.mcp import session_target
    from src.core.mcp.common import ToolError

    try:
        found = await session_target.resolve_target(manager, args, reach=session_target.PINNED, tool=name)
    except ToolError:
        return None
    row_id = getattr(found.info, "session_row_id", None) if found.live else (found.row or {}).get("id")
    try:
        where = await asyncio.to_thread(lead_identity.target_by_row, row_id, None if row_id else found.session_uuid)
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError):
        return Lead(UNKNOWN, session_row_id=row_id)
    if where is None or not _guarded(where.rank):
        return None
    return Lead(where.rank, where.swarm_agent_id, where.project_id, where.session_row_id)


async def target_refusal(manager: Any, caller: Any, name: str, args: Any, called: str = "") -> Optional[str]:
    if name not in TYPING_TOOLS:
        return None
    args = args if isinstance(args, dict) else {}
    lead = await _target_lead(manager, args, name)
    if lead is None:
        return None
    outcome = await asyncio.to_thread(_outcome, lead.rank)
    if outcome is None:
        return None
    rule = ESCAPE_RULE if escapes(args.get("text")) else TYPING_RULE
    await asyncio.to_thread(lead_tools._audit, caller, lead, called or name, name, args, rule, outcome)
    logger.info("lead_lockdown_typing_refusal", tool=name, rank=lead.rank, agent_id=lead.agent_id, rule=rule, outcome=outcome)
    if outcome != lead_audit.REFUSED:
        return None
    return (f"{name} is refused: {_RANK_WORDS.get(lead.rank, 'a lead')} takes no typed input but the owner's. "
            "Do not retry; reach it with crosstalk_send, swarm_report or swarm_ask.")


def paste_refusal(session_id: str, tmux_name: Optional[str], text: str) -> Optional[str]:
    if not paste_guarded(text):
        return None
    lead = lead_identity.resolve_pane(tmux_name or "", (session_id,))
    if not _guarded(lead.rank):
        return None
    outcome = _outcome(lead.rank)
    if outcome is None:
        return None
    pane = SimpleNamespace(current_session_id=session_id, session_id=session_id, tmux_name=tmux_name or "")
    rule = ESCAPE_RULE if escapes(text) else SLASH_RULE
    lead_tools._audit(pane, lead, "paste", "paste", {"text": text}, rule, outcome)
    logger.info("lead_lockdown_paste_refusal", rank=lead.rank, agent_id=lead.agent_id, outcome=outcome)
    if outcome != lead_audit.REFUSED:
        return None
    return (f"a paste starting with '{text.lstrip()[:1]}' into {_RANK_WORDS.get(lead.rank, 'a lead')} is refused: "
            "it would run a shell command, a slash command or a memory write outside the lead's limits; nothing was pasted")
