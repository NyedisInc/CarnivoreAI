
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from urllib.parse import quote

import structlog

from src.config.mcp_launch import CLAUDE_MCP_CONFIG_FLAG, URL_ENV
from src.core.account_switch.shared_mcp import MCP_KEY, read_servers, shared_mcp_path
from src.core.safe_file_write import write_private_file

logger = structlog.get_logger()

FOLDER_NAME = "shared-helpers"
FILE_NAME = "launch.json"
FILE_MODE = 0o600

ROUTE_SUFFIX = "/shared/"


def search_path() -> str:
    from src.core.launch_profiles.installed import path_with_install_dirs

    return path_with_install_dirs(os.environ.get("PATH", os.defpath))


def find_program(command: str, path: Optional[str] = None) -> Optional[str]:
    found = shutil.which(command, path=path or search_path())
    return found if found and os.path.isabs(found) else None


def is_shareable(name: str, entry: Any, marked: Sequence[str]) -> bool:
    if name not in marked or not isinstance(entry, dict) or entry.get("type", "stdio") != "stdio" or "cwd" in entry:
        return False
    command, args, env = entry.get("command"), entry.get("args") or [], entry.get("env") or {}
    if not isinstance(command, str) or not command or not isinstance(args, list) or not isinstance(env, dict):
        return False
    words = [command, *args, *env.keys(), *env.values()]
    return all(isinstance(word, str) and "${" not in word for word in words)


def shared_entry(name: str, marked: Sequence[str]) -> Optional[Dict[str, Any]]:
    entry = (read_servers(shared_mcp_path()) or {}).get(name)
    return entry if is_shareable(name, entry, marked) else None


def http_entry(name: str, entry: Mapping[str, Any]) -> Dict[str, Any]:
    doc: Dict[str, Any] = {
        "type": "http",
        "url": "${" + URL_ENV + "}" + ROUTE_SUFFIX + quote(name, safe=""),
        "headers": {"Authorization": "Bearer ${CLOUDECODE_HOOK_TOKEN}", "X-Carnivore-Session": "${CLOUDECODE_SESSION_ID}"},
    }
    if isinstance(entry.get("timeout"), int):
        doc["timeout"] = entry["timeout"]
    return doc


def launch_args(args: List[str], marked: Sequence[str], state_dir: Callable[[], str]) -> List[str]:
    servers = (read_servers(shared_mcp_path()) or {}) if args and marked else {}
    shared = {name: http_entry(name, entry) for name, entry in servers.items()
              if is_shareable(name, entry, marked) and find_program(entry["command"])}
    if not shared:
        return args
    path = Path(state_dir()) / FOLDER_NAME / FILE_NAME
    content = json.dumps({MCP_KEY: {**servers, **shared}}, indent=2).encode("utf-8")
    try:
        if path.is_symlink() or not path.is_file() or path.read_bytes() != content:
            write_private_file(path.parent, path.name, content, FILE_MODE)
    except OSError as exc:
        logger.warning("shared_helpers_launch_file_failed", error=type(exc).__name__)
        return args
    return [f"{CLAUDE_MCP_CONFIG_FLAG}={path}"]
