
from __future__ import annotations

import asyncio
import functools
import sqlite3
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

import structlog

from src.core import db
from src.core.swarm import lead_audit, lead_burst, lead_identity
from src.core.swarm.lead_identity import SEAT, UNKNOWN, Lead, Target

logger = structlog.get_logger()

OFF, AUDIT, ENFORCE = "off", "audit", "enforce"
MODES = (OFF, AUDIT, ENFORCE)
FLAG_RANKS = ("alpha", "company", "project", SEAT)
READ_DENY = frozenset({"session_shell_get", "session_attach_command", "perf_profile"})
ALWAYS, SWARM_TARGET, SCOPED_TARGET, AUTOMATION, BROWSER, NO_FILES = (
    "always", "swarm_target", "scoped_target", "automation", "browser", "no_files")
_SESSION_TARGETED = frozenset({"session_send_message", "session_restart", "session_wake", "swarm_join"})
_RUNS_WORK = frozenset({"command", "agent", "blueprint_launch"})
_WHY = {
    "not_allowed": "leads orchestrate only",
    "read_deny": "it hands out a shell",
    "plugin_tool": "plugin tools run outside the lead's limits",
    "target_outside_swarm": "the target is not a Swarm agent",
    "target_outside_project": "the target is outside your own project",
    "target_unresolved": "the target could not be resolved",
    "automation_target": "an automation may not run a command or start an agent for a lead",
    "browser_outside": "a lead opens only its own posted pages",
    "file_paths": "a lead may not attach local files",
    "identity_unknown": "who is calling could not be read",
}
_UNCONDITIONAL = frozenset({"not_allowed", "read_deny", "plugin_tool"})
_RANK_WORDS = {"alpha": "SysOp", "company": "company", "project": "project", SEAT: "lead seat", UNKNOWN: "lead"}


@functools.lru_cache(maxsize=1)
def allow_table() -> Dict[str, str]:
    from src.core.mcp import pane_only, tools
    from src.core.mcp.registry import gates

    table: Dict[str, str] = {n: ALWAYS for n in pane_only.STANDING if n.startswith("swarm_")}
    table.update({n: ALWAYS for n in tools.DIRECT_WRITES})
    table.update({n: ALWAYS for n in tools.WRITE_TOOLS
                  if n.startswith("task_manager_") and gates.gate_class(n) in (gates.AGENT, gates.AGENT_DIRECT)})
    table.update({n: ALWAYS for n in ("swarm_spawn", "swarm_card_grant", "swarm_card_pace", "swarm_rename", "swarm_set_look",
                                      "swarm_set_node_order", "swarm_memory_cleanup")})
    table.update({"task_manager_reply": NO_FILES, "crosstalk_send": SWARM_TARGET, "crosstalk_reply": SWARM_TARGET,
                  "session_send_message": SWARM_TARGET, "session_restart": SCOPED_TARGET, "session_wake": SCOPED_TARGET,
                  "swarm_join": SCOPED_TARGET, "automation_create": AUTOMATION, "automation_update": AUTOMATION,
                  "browser_open": BROWSER})
    return {n: c for n, c in table.items() if n in tools.WRITE_TOOLS}


def _create_tools() -> frozenset:
    from src.core.swarm import definition

    return frozenset(t[len(definition.MCP_PREFIX):] for t in definition.CREATE_TOOLS)


def _automation_ok(target: Any) -> bool:
    if not isinstance(target, dict):
        return False
    if target.get("kind") == "sequence":
        steps = target.get("steps")
        return isinstance(steps, list) and bool(steps) and all(_automation_ok(s) for s in steps)
    return isinstance(target.get("kind"), str) and target["kind"] not in _RUNS_WORK


def _browser_ok(args: dict) -> bool:
    url = args.get("url")
    if url is None:
        return "huddle_artifact" in args
    parts = urlsplit(url) if isinstance(url, str) else None
    return parts is not None and not parts.scheme and not parts.netloc and parts.path.startswith("/static/")


def verdict(rank: Optional[str], name: str, args: dict, target: Optional[Tuple[bool, bool]] = None) -> Optional[str]:
    from src.core.mcp import tools
    from src.plugins.host import mcp as cplug_mcp

    if rank is None:
        return None
    if name in READ_DENY:
        return "read_deny"
    if cplug_mcp.SIDECAR_SEP in name:
        return "plugin_tool"
    if name not in tools.WRITE_TOOLS:
        return None
    if rank == UNKNOWN:
        return "identity_unknown"
    condition = allow_table().get(name)
    if condition is None or (rank in ("alpha", "company") and name in _create_tools()):
        return "not_allowed"
    if condition == NO_FILES:
        return "file_paths" if args.get("file_paths") else None
    if condition == AUTOMATION:
        return None if _automation_ok(args.get("target")) else "automation_target"
    if condition == BROWSER:
        return None if _browser_ok(args) else "browser_outside"
    if condition in (SWARM_TARGET, SCOPED_TARGET):
        if target is None:
            return "target_unresolved"
        if condition == SWARM_TARGET:
            return None if target[0] else "target_outside_swarm"
        return None if target[1] else "target_outside_project"
    return None


def sentence(rank: str, name: str, rule: str) -> str:
    return (f"{name} is refused for a {_RANK_WORDS.get(rank, 'lead')} agent: {_WHY.get(rule, 'leads orchestrate only')}. "
            "Do not retry; spawn a child (swarm_spawn) for this.")


def _modes() -> Dict[str, str]:
    from src.config import settings
    from src.config.lead_lockdown import LeadLockdownConfig

    try:
        block = getattr(settings.load_auth_config(), "lead_lockdown", None) or LeadLockdownConfig()
        raw = {r: getattr(block, r) for r in FLAG_RANKS}
    except (FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("lead_lockdown_flag_unreadable", error_type=type(exc).__name__)
        raw = {}
    return {r: raw[r] if raw.get(r) in MODES else (ENFORCE if r in ("alpha", "company") else AUDIT) for r in FLAG_RANKS}


def mode_for(rank: str, modes: Dict[str, str]) -> str:
    if rank == UNKNOWN:
        return max(modes.values(), key=MODES.index)
    return modes.get(rank, AUDIT)


def _in_scope(lead: Lead, where: Target) -> bool:
    if lead.rank in ("project", SEAT):
        return lead.project_id is not None and where.project_id == lead.project_id
    return where.session_row_id is not None and where.session_row_id in lead.scope


async def _target(manager: Any, caller: Any, lead: Lead, name: str, args: dict) -> Optional[Tuple[bool, bool]]:
    from src.core.mcp import session_target
    from src.core.mcp.common import ToolError

    try:
        if name in _SESSION_TARGETED:
            found = await session_target.resolve_target(manager, args, reach=session_target.PINNED, tool=name)
            row_id = getattr(found.info, "session_row_id", None) if found.live else (found.row or {}).get("id")
            where = await asyncio.to_thread(lead_identity.target_by_row, row_id, None if row_id else found.session_uuid)
        elif name == "crosstalk_send":
            to = args.get("to")
            if isinstance(to, str) and _agent_handle(to):
                return True, True
            uuid = await _crosstalk_to(manager, caller, to)
            where = await asyncio.to_thread(lead_identity.target_by_row, None, uuid) if uuid else None
        else:
            from src.core.crosstalk import store

            parent = await asyncio.to_thread(store.get, args.get("message_id")) if isinstance(args.get("message_id"), str) else None
            sender = (parent or {}).get("sender_key") or ""
            if sender == "owner" or sender.startswith("mcp-token:"):
                return True, True
            where = await asyncio.to_thread(lead_identity.target_by_row, None, sender) if sender else None
        paired = await asyncio.to_thread(_paired_seat, lead, where) if where is not None else False
    except (ToolError, db.DatastoreUnreadableError, sqlite3.Error, OSError):
        return None
    if where is None:
        return None
    return where.swarm_agent_id is not None or paired, _in_scope(lead, where)


def _paired_seat(lead: Lead, where: Target) -> bool:
    if lead.rank != "project" or lead.project_id is None or where.swarm_agent_id is not None or where.session_row_id is None:
        return False
    return lead_identity.seat_project(where.session_row_id) == lead.project_id


def _agent_handle(to: str) -> bool:
    from src.core.crosstalk import bus

    return bool(to.strip()) and bus._AGENT_HANDLE.match(to.strip()) is not None


async def _crosstalk_to(manager: Any, caller: Any, to: Any) -> Optional[str]:
    from src.core.crosstalk import directory

    if not isinstance(to, str) or not to.strip():
        return None
    cards = await directory.list_cards(manager, self_tmux=caller.tmux_name, include_asleep=True)
    result = await directory.resolve_handle_async(to, cards)
    if not result.matches or result.ambiguous or result.tier not in directory.EXACT_TIERS:
        return None
    uuid = result.matches[0].get("session_uuid")
    return uuid if isinstance(uuid, str) and uuid else None


def _audit(caller: Any, lead: Lead, called: str, name: str, args: dict, rule: str, outcome: str) -> Optional[float]:
    from src.core.flow_data import mcp_event_fields
    from src.core.mcp import beast_mode

    at = lead_audit.now()
    try:
        lead_audit.write(lead_audit.Row(
            at=at, tool_called=called, tool=name, session_id=caller.current_session_id or caller.session_id,
            session_row_id=lead.session_row_id, tmux_name=caller.tmux_name, agent_id=lead.agent_id, rank=lead.rank or "",
            project_id=lead.project_id, turn_authority=lead.turn_authority, beast_armed=beast_mode.beast_enabled(),
            beast_writes=beast_mode.writes_handled(), rule=rule, outcome=outcome,
            target_ids=mcp_event_fields.target_ids(args), args_hash=lead_audit.args_hash(args)))
        return at
    except (sqlite3.Error, OSError) as exc:
        logger.warning("lead_lockdown_audit_failed", tool=name, rule=rule, error_type=type(exc).__name__)
        lead_burst.audit_failed(caller.tmux_name, name, outcome)
        return None


def _resolve(caller: Any) -> Lead:
    if caller.proxied_agent_id:
        return lead_identity.resolve_proxied(int(caller.proxied_agent_id))
    return lead_identity.resolve_pane(caller.tmux_name, (caller.current_session_id, caller.session_id))


def listing_rank(caller: Any) -> Optional[str]:
    if caller is None or getattr(caller, "external", False):
        return None
    modes = _modes()
    if ENFORCE not in modes.values():
        return None
    lead = _resolve(caller)
    if lead.rank in (None, UNKNOWN) or mode_for(lead.rank, modes) != ENFORCE:
        return None
    return lead.rank


def listed_out(rank: Optional[str], name: str) -> bool:
    return rank is not None and verdict(rank, name, {}, (True, True)) in _UNCONDITIONAL


async def _stored_automation(manager: Any, args: dict) -> dict:
    from src.core.mcp import automation_tools
    from src.core.mcp.common import ToolError

    if "target" in args or not isinstance(args.get("automation_id"), str):
        return args
    try:
        stored = await automation_tools._stored(manager, args["automation_id"])
    except ToolError:
        return args
    return {**args, "target": stored.get("target")}


async def refusal(manager: Any, caller: Any, name: str, args: Any, called: str = "") -> Optional[str]:
    from src.core.mcp import tools
    from src.plugins.host import mcp as cplug_mcp

    if getattr(caller, "external", False):
        return None
    if name not in tools.WRITE_TOOLS and name not in READ_DENY and cplug_mcp.SIDECAR_SEP not in name:
        return None
    modes = await asyncio.to_thread(_modes)
    if all(m == OFF for m in modes.values()):
        return None
    args = args if isinstance(args, dict) else {}
    lead = await asyncio.to_thread(_resolve, caller)
    if lead.rank is None:
        return None
    mode = mode_for(lead.rank, modes)
    if mode == OFF:
        return None
    needs_target = allow_table().get(name) in (SWARM_TARGET, SCOPED_TARGET) and lead.rank != UNKNOWN
    target = await _target(manager, caller, lead, name, args) if needs_target else None
    judged = await _stored_automation(manager, args) if name == "automation_update" and lead.rank != UNKNOWN else args
    rule = verdict(lead.rank, name, judged, target)
    if rule is None:
        return None
    outcome = lead_audit.REFUSED if mode == ENFORCE else lead_audit.WOULD_REFUSE
    at = await asyncio.to_thread(_audit, caller, lead, called or name, name, args, rule, outcome)
    logger.info("lead_lockdown_refusal", tool=name, rank=lead.rank, agent_id=lead.agent_id, rule=rule, outcome=outcome)
    if mode != ENFORCE:
        return None
    if at is not None and await asyncio.to_thread(lead_burst.crossed, lead.session_row_id, at):
        await lead_burst.announce(lead, caller.tmux_name, name, at)
    return sentence(lead.rank, name, rule)
