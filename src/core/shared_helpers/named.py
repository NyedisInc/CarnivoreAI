
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

PER_AGENT_PREFIX = "per-agent:"
PLUGIN_PREFIX = "plugin:"
SKILLS_DIR_KEY = "@skills-dir"
PLUGIN_ROOT_ENV = "CLAUDE_PLUGIN_ROOT"

_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


@dataclass(frozen=True)
class Helper:

    name: str
    entry: Mapping[str, Any]
    per_agent: bool = False
    plugin: str = ""

    @property
    def wants_shell(self) -> bool:
        return self.per_agent or bool(self.plugin)


@dataclass(frozen=True)
class _Item:

    name: str
    plugin: str
    per_agent: bool


def _items(marked: Sequence[str]) -> List[_Item]:
    out = []
    for text in marked:
        rest = text.removeprefix(PER_AGENT_PREFIX)
        plugin, name = "", rest
        if rest.startswith(PLUGIN_PREFIX):
            plugin, _, name = rest.removeprefix(PLUGIN_PREFIX).partition(":")
            if not plugin:
                continue
        if name:
            out.append(_Item(name, plugin, rest != text))
    return out


def names_a_plugin(marked: Sequence[str]) -> bool:
    return any(item.plugin for item in _items(marked))


def references(entry: Mapping[str, Any]) -> FrozenSet[str]:
    return frozenset(m[1] for value in (entry.get("env") or {}).values() for m in _REFERENCE.finditer(value))


def filled_env(entry: Mapping[str, Any], values: Mapping[str, str]) -> Optional[Dict[str, str]]:
    env = entry.get("env") or {}
    if any(m[2] is None and not values.get(m[1]) for value in env.values() for m in _REFERENCE.finditer(value)):
        return None
    return {name: _REFERENCE.sub(lambda m: values.get(m[1]) or m[2] or "", value) for name, value in env.items()}


def _is_program(entry: Any) -> bool:
    if not isinstance(entry, dict) or entry.get("type", "stdio") != "stdio" or "cwd" in entry:
        return False
    command, args, env = entry.get("command"), entry.get("args") or [], entry.get("env") or {}
    if not isinstance(command, str) or not command or not isinstance(args, list) or not isinstance(env, dict):
        return False
    return all(isinstance(word, str) for word in (*args, *env.keys(), *env.values()))


def owners_helpers(servers: Mapping[str, Any], marked: Sequence[str]) -> Dict[str, Helper]:
    out = {}
    for item in _items(marked):
        entry = servers.get(item.name)
        if item.plugin or not _is_program(entry):
            continue
        words = (entry["command"], *(entry.get("args") or []), *(w for pair in (entry.get("env") or {}).items() for w in pair))
        if not any("${" in word for word in words):
            out.setdefault(item.name, Helper(item.name, entry, item.per_agent))
    return out


def plugin_copy(config_dir: Path, plugin: str) -> Optional[Tuple[str, Path]]:
    from src.core.session_contents import claude_files

    found = {(key, root.resolve()) for key, root, _ in claude_files.installed_plugins(config_dir)
             if claude_files.plugin_label(key) == plugin}
    folder = config_dir / "skills" / plugin
    if Path(plugin).name == plugin and claude_files.read_json(folder / ".claude-plugin" / "plugin.json").get("name") == plugin:
        found.add((plugin + SKILLS_DIR_KEY, folder.resolve()))
    return found.pop() if len(found) == 1 else None


def _servers_in(value: Any, root: Path) -> Dict[str, Any]:
    from src.core.session_contents.entries import read_json

    if isinstance(value, dict):
        return value
    if isinstance(value, str) and (path := (root / value).resolve()).is_relative_to(root):
        doc = read_json(path)
        return _servers_in(doc.get("mcpServers", doc), root) if doc else {}
    merged: Dict[str, Any] = {}
    for part in value if isinstance(value, list) else []:
        merged = {**_servers_in(part, root), **merged} if not isinstance(part, list) else merged
    return merged


def _plugin_entry(config_dir: Path, key: str, root: Path, server: str) -> Optional[Dict[str, Any]]:
    from src.core.session_contents.entries import read_json

    plugin, _, market = key.partition("@")
    places = [".mcp.json", read_json(root / ".claude-plugin" / "plugin.json").get("mcpServers")]
    known = read_json(config_dir / "plugins" / "known_marketplaces.json").get(market)
    if isinstance(known, dict) and isinstance(known.get("installLocation"), str):
        listed = read_json(Path(known["installLocation"]) / ".claude-plugin" / "marketplace.json").get("plugins")
        places += [line.get("mcpServers") for line in (listed if isinstance(listed, list) else [])
                   if isinstance(line, dict) and line.get("name") == plugin]
    entry = next((servers[server] for place in places if server in (servers := _servers_in(place, root))), None)
    if not _is_program(entry):
        return None

    def with_folder(text: str) -> str:
        return text.replace("${" + PLUGIN_ROOT_ENV + "}", str(root))

    command, args = with_folder(entry["command"]), [with_folder(arg) for arg in entry.get("args") or []]
    env = {PLUGIN_ROOT_ENV: str(root), **{name: with_folder(value) for name, value in (entry.get("env") or {}).items()}}
    if any("${" in word for word in (command, *args, *env)) or any("${" in _REFERENCE.sub("", value) for value in env.values()):
        return None
    return {**entry, "command": command, "args": args, "env": env}


def plugin_helpers(marked: Sequence[str]) -> List[Tuple[Helper, str, Path]]:
    from src.core.session_contents.claude import default_config_dir

    out: Dict[str, Tuple[Helper, str, Path]] = {}
    for item in _items(marked):
        copy = plugin_copy(default_config_dir(), item.plugin) if item.plugin else None
        entry = _plugin_entry(default_config_dir(), *copy, item.name) if copy else None
        if copy and entry:
            own_name = f"{PLUGIN_PREFIX}{item.plugin}:{item.name}"
            out.setdefault(item.name, (Helper(item.name, entry, item.per_agent, own_name), *copy))
    return list(out.values())


def find(name: str, marked: Sequence[str]) -> Optional[Helper]:
    from src.core.account_switch.shared_mcp import read_servers, shared_mcp_path

    if not any(item.name == name for item in _items(marked)):
        return None
    servers = read_servers(shared_mcp_path()) or {}
    if name in servers:
        return owners_helpers(servers, marked).get(name)
    return next((helper for helper, _key, _root in plugin_helpers(marked) if helper.name == name), None)
