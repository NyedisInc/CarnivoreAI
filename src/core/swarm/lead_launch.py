
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import structlog

from src.config.launch_profiles import LaunchProfile
from src.core.swarm.definition import UPPER_RANKS

logger = structlog.get_logger(__name__)

_REPO_SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
HOOKS_OFF_KEY = "disableAllHooks"


class SettingsShapeError(ValueError):
    pass


def capable_refusal(profile: LaunchProfile) -> Optional[str]:
    tail = "; a lead runs only on a plain claude profile"
    if profile.harness != "claude":
        return f"its launch profile {profile.id!r} runs {profile.harness}, not claude{tail}"
    if profile.custom_command is not None:
        return f"its launch profile {profile.id!r} runs a custom command, which can drop the lockdown flags{tail}"
    if profile.agent is not None and profile.agent.process not in (None, "claude"):
        return f"its launch profile {profile.id!r} runs {profile.agent.process}, not claude{tail}"
    return None


def repo_hooks(repo_dir: str) -> Optional[str]:
    for rel in _REPO_SETTINGS:
        path = Path(repo_dir) / rel
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            logger.warning("swarm_repo_hooks_unreadable", path=str(path), error=type(exc).__name__)
            return f"its repo settings file {path} cannot be read, so whether it carries hooks is unknown"
        if not isinstance(doc, dict) or doc.get("hooks"):
            return f"its repo settings file {path} carries hooks, and every hook is a shell command"
    return None


def set_hooks_off(settings_file: Path, off: bool) -> bool:
    from src.core.swarm import memory

    try:
        data = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}
        if not isinstance(data, dict):
            raise SettingsShapeError("settings file is not a JSON object")
        updated = {**data, HOOKS_OFF_KEY: True} if off else {k: v for k, v in data.items() if k != HOOKS_OFF_KEY}
        if updated != data:
            memory.atomic_write(settings_file, json.dumps(updated, indent=2) + "\n")
    except (OSError, ValueError) as exc:
        logger.warning("swarm_hooks_off_unwritten", path=str(settings_file), error=type(exc).__name__)
        return False
    return True


def _parent_name(agent: Dict[str, Any]) -> Optional[str]:
    from contextlib import closing

    from src.config import settings as app_settings
    from src.core import db
    from src.core.swarm import store

    if agent.get("parent_id") is None:
        return None
    try:
        with closing(db.connect(db.db_path_for(app_settings.get_state_dir()), create=False)) as conn:
            parent = store.get_agent(conn, int(agent["parent_id"]))
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError):
        return None
    return (parent or {}).get("display_name")


def pin_definition(agent: Dict[str, Any]) -> Optional[str]:
    from src.core.swarm import body_create, definition, memory
    from src.core.swarm.types import CreateRefused

    try:
        path, text = body_create.definition_files(agent, _parent_name(agent))[0]
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return None
        if not definition.is_swarm_definition(Path(agent["repo_dir"]), agent["slug"], path):
            return f"its definition {path} is not one Swarm wrote, so it cannot be pinned"
        memory.atomic_write(path, text)
    except (CreateRefused, memory.SwarmFileError, OSError) as exc:
        logger.warning("swarm_definition_pin_failed", agent_id=agent.get("id"), error_type=type(exc).__name__)
        return f"its definition cannot be re-rendered ({type(exc).__name__})"
    logger.info("swarm_definition_pinned", agent_id=agent.get("id"), file=path.name)
    return None


def _profile_refusal(agent: Dict[str, Any], config_path: Path, launched_as: Optional[str]) -> Optional[Tuple[str, str]]:
    from src.core.launch_profiles.resolve import LaunchProfileNotFound, LaunchRequest, pick_profile
    from src.core.launch_profiles.store import LaunchProfileError, LaunchProfileStore
    from src.core.swarm import profiles

    try:
        profile_id = launched_as or profiles.effective_profile(agent) or agent["harness"]
        picked = pick_profile(LaunchRequest(profiles=tuple(LaunchProfileStore(config_path).list()), agent_type=profile_id))
    except (LaunchProfileError, LaunchProfileNotFound) as exc:
        logger.warning("swarm_launch_profile_unreadable", error=str(exc)[:200])
        return "harness", "its launch profiles cannot be read, so what it launches on cannot be checked"
    refusal = capable_refusal(picked)
    if refusal:
        return "harness", refusal
    refusal = profiles.posture_refusal(agent, config_path, launched_as)
    return ("posture", refusal) if refusal else None


def _audit(agent: Dict[str, Any], rule: str, outcome: str) -> None:
    from src.core.mcp import beast_mode
    from src.core.swarm import lead_audit

    try:
        lead_audit.write(lead_audit.Row(
            at=lead_audit.now(), tool_called="launch", tool="launch", session_id="", session_row_id=agent.get("session_row_id"),
            tmux_name="", agent_id=agent.get("id"), rank=str(agent["rank"]), project_id=agent.get("project_id"), turn_authority="none",
            beast_armed=beast_mode.beast_enabled(), beast_writes=beast_mode.writes_handled(), rule=rule, outcome=outcome,
            target_ids=None, args_hash=lead_audit.args_hash({"agent_id": agent.get("id"), "rule": rule})))
    except (sqlite3.Error, OSError) as exc:
        logger.warning("lead_launch_audit_failed", agent_id=agent.get("id"), rule=rule, error_type=type(exc).__name__)


def check(agent: Dict[str, Any], settings_file: Path, launched_as: Optional[str] = None) -> None:
    if agent["rank"] not in UPPER_RANKS:
        return
    from src.config import settings as app_settings
    from src.core.swarm import lead_audit, lead_tools
    from src.core.swarm.launch import SwarmLaunchRefused

    mode = lead_tools.mode_for(str(agent["rank"]), lead_tools._modes())
    enforce = mode == lead_tools.ENFORCE
    hooks_set = set_hooks_off(settings_file, enforce)
    if mode == lead_tools.OFF:
        return
    found = _profile_refusal(agent, Path(app_settings.auth_config_file).expanduser(), launched_as)
    app_settings.drop_auth_config_cache()
    if found is None:
        pinned = pin_definition(agent)
        found = ("definition", pinned) if pinned else None
    if found is None:
        hooks = repo_hooks(agent["repo_dir"])
        if hooks and not (enforce and hooks_set):
            found = ("repo_hooks", hooks)
    if found is None:
        return
    rule, sentence = found
    _audit(agent, rule, lead_audit.REFUSED if enforce else lead_audit.WOULD_REFUSE)
    logger.info("lead_launch_refusal", agent_id=agent.get("id"), rank=agent["rank"], rule=rule, mode=mode)
    if enforce:
        raise SwarmLaunchRefused(f"{agent.get('display_name') or agent.get('slug')} may not launch: {sentence}")


ARGV_READS, ARGV_WAIT_S = 5, 2.0
ARGV_CARD_PREFIX = "lockdown_argv:"
_pending: set = set()


def _is_claude(tokens: list) -> bool:
    if not tokens:
        return False
    if Path(tokens[0]).name == "claude":
        return True
    return Path(tokens[0]).name == "node" and len(tokens) > 1 and (
        Path(tokens[1]).name == "claude" or tokens[1].endswith("claude-code/cli.js"))


def argv_ok(commands: list) -> bool:
    from src.core.swarm.launch import _UPPER_CLI_TOOLS

    for line in commands:
        tokens = str(line).split()
        if not _is_claude(tokens):
            continue
        tools = [tokens[i + 1] for i, t in enumerate(tokens[:-1]) if t == "--tools"]
        tools += [t.split("=", 1)[1] for t in tokens if t.startswith("--tools=")]
        if "--strict-mcp-config" in tokens and tools == [_UPPER_CLI_TOOLS]:
            return True
    return False


def _pane_commands(socket: str, tmux_name: str) -> Optional[list]:
    from src.core import conversation_writers
    from src.core.tmux_session_pane_pid import probe_session_pane_pid

    pid = probe_session_pane_pid(tmux_name, socket=socket)
    if pid is None:
        return None
    try:
        table = conversation_writers.read_process_table()
    except conversation_writers.MeasureError:
        return None
    return [p.command for p in table.descendants(pid)]


async def measure_argv(app_state: Any, agent: Dict[str, Any], tmux_name: str) -> Optional[bool]:
    import asyncio

    from src.core.swarm import lead_audit, lead_tools

    if agent.get("rank") not in UPPER_RANKS:
        return None
    mode = lead_tools.mode_for(str(agent["rank"]), await asyncio.to_thread(lead_tools._modes))
    if mode == lead_tools.OFF:
        return None
    manager = getattr(app_state, "session_manager", None)
    if manager is None:
        return None
    socket = manager.tmux_socket_name()
    seen = None
    for attempt in range(ARGV_READS):
        if attempt:
            await asyncio.sleep(ARGV_WAIT_S)
        commands = await asyncio.to_thread(_pane_commands, socket, tmux_name)
        if commands is not None:
            seen = commands
            if argv_ok(commands):
                return True
    if seen is None:
        logger.warning("lead_argv_unmeasured", agent_id=agent.get("id"), tmux_name=tmux_name)
        return None
    enforce = mode == lead_tools.ENFORCE
    await asyncio.to_thread(_audit, agent, "argv", lead_audit.REFUSED if enforce else lead_audit.WOULD_REFUSE)
    logger.warning("lead_argv_missing_flags", agent_id=agent.get("id"), tmux_name=tmux_name, mode=mode)
    if enforce:
        from src.core.swarm import body

        try:
            await body.sleep(app_state, int(agent["id"]), "failed")
        except Exception as exc:  # noqa: BLE001
            logger.warning("lead_argv_sleep_failed", agent_id=agent.get("id"), error_type=type(exc).__name__)
        await body._card(agent, "lead stopped: launch flags missing",
                         f"{agent.get('display_name') or agent.get('slug')} was put to sleep: its running claude process does not "
                         "carry the lead lockdown flags (--tools, --strict-mcp-config), so a wrapper or profile dropped them.",
                         f"{ARGV_CARD_PREFIX}{agent.get('id')}")
    return False


def schedule_argv_check(app_state: Any, agent: Dict[str, Any], tmux_name: str) -> None:
    import asyncio

    if agent.get("rank") not in UPPER_RANKS or agent.get("host_key", "local") != "local":
        return
    task = asyncio.get_running_loop().create_task(measure_argv(app_state, agent, tmux_name))
    _pending.add(task)
    task.add_done_callback(_pending.discard)
