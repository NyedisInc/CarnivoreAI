
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List

import structlog

from src.config import claude_settings_arg
from src.config.errors import StateDirUnavailableError
from src.core.approvals import beast_grid
from src.core.mcp import beast_mode
from src.core.pack.jobs import full_flag
from src.core.pack.jobs.launch_line import HOOK_SCRIPT as DELEGATE_SCRIPT

log = structlog.get_logger(__name__)

SETTINGS_FLAG = claude_settings_arg.SETTINGS_FLAG
PERMISSION_SCRIPT = Path(__file__).with_name("permission_hook.py")
_FILTERED = r'''[ ! -e {flag} ] || {{ d=$(cat); printf %s "$d" | {cut}grep -qiEf {flag} 2>/dev/null; [ $? = 1 ] || printf %s "$d" | {run} {flag}; }}'''
_CUT = r'''LC_ALL=C sed 's/"tool_response":.*//' | '''


def permission_hook_wanted() -> bool:
    try:
        return any(beast_mode.ticked_in(beast_grid.ROW_CLAUDE_PERMISSION, mode) for mode in beast_grid.MODES)
    except Exception as exc:  # noqa: BLE001
        log.warning("permission_hook_policy_failed", error_type=type(exc).__name__)
        return False


def _command(script: Path) -> str:
    return f"{shlex.quote(sys.executable or 'python3')} -I {shlex.quote(str(script))}"


def _delegate_command(filtered: bool, after: bool = False) -> str:
    run = f"{shlex.quote(sys.executable or 'python3')} -I -S {shlex.quote(str(DELEGATE_SCRIPT))}"
    try:
        flag = shlex.quote(str(full_flag.path()))
    except StateDirUnavailableError as exc:
        log.warning("launch_hooks_no_flag_path", error_type=type(exc).__name__)
        return run
    if not filtered:
        return f"[ ! -e {flag} ] || exec {run} {flag}"
    return _FILTERED.format(flag=flag, run=run, cut=_CUT if after else "")


def _entries(delegate: bool, permission: bool) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    if delegate:
        block, done = ([{"matcher": "Bash", "hooks": [{"type": "command", "command": _delegate_command(True, after), "timeout": 2}]}] for after in (False, True))
        agents = [{"matcher": "Agent|Task", "hooks": [{"type": "command", "command": _delegate_command(False), "timeout": 2}]}]
        out["PreToolUse"], out["PostToolUse"] = [*block, *agents], done
    if permission:
        out["PermissionRequest"] = [{"hooks": [{"type": "command", "command": _command(PERMISSION_SCRIPT), "timeout": 3}]}]
    return out


def _readable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.R_OK)


def add_hooks(args: List[str], *, delegate: bool, permission: bool) -> List[str]:
    if not (delegate or permission):
        return list(args)
    scripts = ([DELEGATE_SCRIPT] if delegate else []) + ([PERMISSION_SCRIPT] if permission else [])
    if not all(_readable(s) for s in scripts):
        log.warning("launch_hooks_script_unreadable", scripts=[str(s) for s in scripts])
        return list(args)
    merged = claude_settings_arg.merge(args, {"hooks": _entries(delegate, permission)})
    if merged is None:
        log.warning("launch_hooks_settings_unmergeable")
        return list(args)
    return merged
