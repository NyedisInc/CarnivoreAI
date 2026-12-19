
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Sequence

import structlog

logger = structlog.get_logger()

AGY = "agy"
PROJECT_DOT_DIRS = (".agents", ".agent", "_agents", "_agent")
SHARED_WITH = (AGY,)


RANK_CLI = 0
RANK_PROJECT = 10
RANK_PERSONAL = 100
RANK_AGENTS_HOME = 110
RANK_BUILTIN = 200
NO_RANK = -1


class AgyRoot(NamedTuple):

    kind: str
    path: str
    plugin: str = ""
    rank: int = NO_RANK


def agy_home(home: Path) -> Path:
    return home / ".gemini"


def agy_installed(home: Path) -> bool:
    base = agy_home(home)
    return (base / "antigravity-cli").is_dir() or (base / "config").is_dir()


def _plugin_overrides(home: Path) -> Dict[str, bool]:
    try:
        with open(agy_home(home) / "config" / "config.json", "rb") as handle:
            data = json.loads(handle.read(256 * 1024))
    except (OSError, ValueError) as exc:
        logger.debug("agy_config_unreadable", error=type(exc).__name__)
        return {}
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        return {}
    return {str(k): v.get("enabled") is not False for k, v in plugins.items() if isinstance(v, dict) and "enabled" in v}


def _declared_disabled(plugin_dir: Path) -> bool:
    try:
        with open(plugin_dir / "plugin.json", "rb") as handle:
            data = json.loads(handle.read(64 * 1024))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("disabled") is True


def plugin_enabled(plugin_dir: Path, overrides: Dict[str, bool]) -> bool:
    if plugin_dir.name in overrides:
        return overrides[plugin_dir.name]
    return not _declared_disabled(plugin_dir)


def _plugin_skill_roots(parent: Path, overrides: Dict[str, bool]) -> List[AgyRoot]:
    try:
        entries = sorted((e for e in os.scandir(parent) if e.is_dir(follow_symlinks=False)), key=lambda e: e.name)
    except OSError:
        return []
    out: List[AgyRoot] = []
    for entry in entries:
        if plugin_enabled(Path(entry.path), overrides) and os.path.isdir(os.path.join(entry.path, "skills")):
            out.append(AgyRoot("plugin", os.path.join(entry.path, "skills"), entry.name))
    return out


def user_skill_roots(home: Path) -> List[AgyRoot]:
    base = agy_home(home)
    overrides = _plugin_overrides(home)
    roots = [AgyRoot("personal", str(base / "config" / "skills"), rank=RANK_PERSONAL)]
    for offset, cli in enumerate((base / "antigravity-cli" / "skills", base / "skills")):
        if cli.is_dir():
            roots.append(AgyRoot("cli", str(cli), rank=RANK_CLI + offset))
    roots.append(AgyRoot("agents_home", str(home / ".agents" / "skills"), rank=RANK_AGENTS_HOME))
    roots += _plugin_skill_roots(base / "config" / "plugins", overrides)
    roots += _plugin_skill_roots(base / "antigravity-cli" / "builtin" / "plugins", overrides)
    for rel in ("builtin/skills", "builtin/contrib/skills"):
        path = base / "antigravity-cli" / rel
        if path.is_dir():
            roots.append(AgyRoot("builtin", str(path), rank=RANK_BUILTIN))
    return roots


def project_skill_roots(directories: Sequence[str], *, only_existing: bool = True) -> List[AgyRoot]:
    out: List[AgyRoot] = []
    for depth, directory in enumerate(directories):
        for index, dot in enumerate(PROJECT_DOT_DIRS):
            path = os.path.join(directory, dot, "skills")
            if not only_existing or os.path.isdir(path):
                out.append(AgyRoot("project", path, rank=RANK_PROJECT + depth * len(PROJECT_DOT_DIRS) + index))
    return out


BUILTIN_SKILLS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "agy-builtin-skills.json"

LOADED, NOT_LOADED, NOT_MEASURED = "loaded", "not_loaded", "not_measured"

_MEASURED_CACHE: Dict[tuple, tuple] = {}
_LOGGED: set = set()
_CHECKSUM_CACHE: Dict[tuple, str] = {}


def _log_once(key: tuple, event: str, **fields: str) -> None:
    if key not in _LOGGED:
        _LOGGED.add(key)
        logger.warning(event, **fields)


def _validated(data: object) -> Optional[tuple]:
    if not isinstance(data, dict) or not isinstance(data.get("loaded"), list) or not all(isinstance(i, str) for i in data["loaded"]):
        return None
    checksum = data.get("checksum")
    if checksum is not None and not (isinstance(checksum, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in checksum.items())):
        return None
    text = "\n".join(f"{k}:{v}" for k, v in sorted((checksum or {}).items()))
    return frozenset(data["loaded"]), text


def _measured() -> tuple:
    try:
        info = BUILTIN_SKILLS_PATH.stat()
        key = (str(BUILTIN_SKILLS_PATH), info.st_mtime_ns, info.st_size)
        if key in _MEASURED_CACHE:
            return _MEASURED_CACHE[key]
        parsed = _validated(json.loads(BUILTIN_SKILLS_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        _log_once(("unreadable", type(exc).__name__), "agy_builtin_skills_unreadable", error=type(exc).__name__)
        return frozenset(), ""
    if parsed is None:
        _log_once(("malformed",), "agy_builtin_skills_malformed")
        return frozenset(), ""
    _MEASURED_CACHE.clear()
    _MEASURED_CACHE[key] = parsed
    return parsed


def _loaded_builtin_folders() -> FrozenSet[str]:
    return _measured()[0]


def _builtin_dir(root_path: str) -> Optional[tuple]:
    tail = root_path.replace(os.sep, "/")
    for suffix in ("builtin/contrib/skills", "builtin/skills"):
        if tail.endswith("/" + suffix):
            return root_path[: len(root_path) - len(suffix) - 1] + os.sep + "builtin", suffix
    return None


def installed_checksum(builtin_dir: str) -> Optional[str]:
    path = os.path.join(builtin_dir, ".checksum")
    try:
        info = os.stat(path)
        key = (path, info.st_mtime_ns, info.st_size)
        if key not in _CHECKSUM_CACHE:
            with open(path, "r", encoding="utf-8") as handle:
                lines = sorted(line.strip() for line in handle.read(4096).splitlines() if line.strip())
            _CHECKSUM_CACHE.clear()
            _CHECKSUM_CACHE[key] = "\n".join(lines)
        return _CHECKSUM_CACHE[key]
    except (OSError, ValueError):
        return None


def builtin_skill_status(root_path: str, folder: str) -> str:
    where = _builtin_dir(root_path)
    if where is None:
        return LOADED
    builtin_dir, suffix = where
    loaded, recorded = _measured()
    if f"{suffix}/{folder}" in loaded:
        return LOADED
    current = installed_checksum(builtin_dir)
    if recorded and current is not None and current != recorded:
        _log_once(("stale", builtin_dir, current), "agy_builtin_skills_list_stale", recorded=recorded.split("\n")[0][:20], current=current.split("\n")[0][:20])
        return NOT_MEASURED
    return NOT_LOADED


def builtin_skill_loaded(root_path: str, folder: str) -> bool:
    return builtin_skill_status(root_path, folder) == LOADED
