
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

import structlog

from src.config import claude_settings_arg
from src.config.mcp_launch import CLAUDE_MCP_CONFIG_FLAG, URL_ENV
from src.core.account_switch.shared_mcp import MCP_KEY, read_servers, shared_mcp_path
from src.core.safe_file_write import write_private_file
from src.core.shared_helpers.named import SKILLS_DIR_KEY, Helper, names_a_plugin, owners_helpers, plugin_copy, plugin_helpers, references
from src.core.shared_helpers.start import can_start

logger = structlog.get_logger()

FOLDER_NAME = "shared-helpers"
FILE_NAME = "launch.json"
FILE_MODE = 0o600

ROUTE_SUFFIX = "/shared/"

DENY_KEY = "deniedMcpServers"
ALLOW_KEY = "allowedMcpServers"
OWN_RULES = ("--strict-mcp-config", "--setting-sources", "--safe-mode", "--bare", "--restricted")
MIN_VERSION: Tuple[int, int, int] = (2, 1, 347)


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
    shared = {name: http_entry(name, helper.entry) for name, helper in owners_helpers(servers, marked).items() if can_start(helper)}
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


def _plugin_is_on(key: str, root: Path, plugin: str, config_dir: Path, layers: List[tuple]) -> bool:
    from src.core.session_contents.claude_files import enabled_plugins

    return plugin_copy(config_dir, plugin) == (key, root) and enabled_plugins(layers).get(key, key.endswith(SKILLS_DIR_KEY))


def with_plugin_helpers(args: List[str], marked: Sequence[str], *, profile_flags: Sequence[str] = (),
                        profile_env: Optional[Mapping[str, str]] = None, working_dir: Optional[str] = None) -> List[str]:
    if not names_a_plugin(marked) or any(arg.split("=", 1)[0] in OWN_RULES for arg in (*args, *profile_flags)):
        return args
    if claude_settings_arg.find(list(profile_flags)) is not None:
        return args
    from src.core.mcp_health.config_claude import claude_servers
    from src.core.mcp_health.disabled import name_keys
    from src.core.pack.trust_carry.store import canonical_root, git_top
    from src.core.session_contents import claude_files
    from src.core.session_contents.entries import folder_chain
    from src.core.session_titles import remote_control_launch

    env = profile_env or {}
    account = remote_control_launch.launch_config_dir(env)
    config_dir = Path(account).expanduser() if account else Path(remote_control_launch.DEFAULT_CONFIG_DIR).expanduser()
    layers = claude_files.settings_layers(
        config_dir, claude_files.project_claude_dirs(folder_chain(working_dir), config_dir))
    if (own := claude_settings_arg.find(args)) is not None:
        layers.append((config_dir, "", claude_settings_arg.load(own[2]) or {}))
    if any(key in doc for _, _, doc in layers for key in (ALLOW_KEY, DENY_KEY)):
        return args
    folders = {working_dir, os.path.realpath(working_dir)} if working_dir else {None}
    if working_dir and (top := git_top(os.path.realpath(working_dir))):
        folders.add(canonical_root(*top))
    known = [claude_servers("", folder, account) for folder in folders]
    switched_off = frozenset().union(*(config.excluded for config in known))
    in_use = name_keys(list(read_servers(shared_mcp_path()) or {})).union(*(config.configured for config in known))
    served: List[Helper] = [
        helper for helper, key, root in plugin_helpers(marked)
        if not name_keys([helper.plugin]) & switched_off and not name_keys([helper.name]) & in_use
        and not references(helper.entry) & env.keys()
        and _plugin_is_on(key, root, helper.plugin.split(":")[1], config_dir, layers) and can_start(helper)]
    version = remote_control_launch.installed_version() if served else None
    if version is None or version < MIN_VERSION:
        return args
    denied = claude_settings_arg.merge(args, {DENY_KEY: [{"serverName": helper.plugin} for helper in served]})
    if denied is None:
        return args
    entries = {helper.name: http_entry(helper.name, helper.entry) for helper in served}
    return [*denied, f"{CLAUDE_MCP_CONFIG_FLAG}={json.dumps({MCP_KEY: entries}, separators=(',', ':'))}"]
