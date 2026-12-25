
from __future__ import annotations

import contextvars
import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, List, Mapping, Optional, Sequence, Tuple

import structlog

logger = structlog.get_logger(__name__)

SETTING_KEY = "remoteControlAtStartup"
DEFAULT_CONFIG_DIR = "~/.claude"
MANAGED_SETTINGS_PATH = "/Library/Application Support/ClaudeCode/managed-settings.json"
CONFIG_DIR_ENV = "CLAUDE_CONFIG_DIR"
MIN_VERSION: Tuple[int, int, int] = (2, 1, 205)
_CARRIED_PREFIXES: Tuple[str, ...] = ("--remote-control", "--rc", "--no-remote-control", "--no-rc")
_ONE_SHOT_FLAGS: Tuple[str, ...] = ("-p", "--print")
_VERSION_TTL_SECONDS = 300.0

_launch_account: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("launch_account", default=None)
_launch_config_dir: contextvars.ContextVar[Optional[Tuple[Optional[str]]]] = contextvars.ContextVar(
    "launch_config_dir", default=None)
_version_cache: List[Tuple[float, Optional[Tuple[int, int, int]]]] = []


@contextmanager
def launching_on(account_id: Optional[str]) -> Iterator[None]:
    token = _launch_account.set(account_id)
    try:
        yield
    finally:
        _launch_account.reset(token)


@contextmanager
def launching_in(config_dir: Optional[str]) -> Iterator[None]:
    token = _launch_config_dir.set((config_dir or None,))
    try:
        yield
    finally:
        _launch_config_dir.reset(token)


def current_launch_account() -> Optional[str]:
    return _launch_account.get()


def _setting_in(path: Path) -> Optional[bool]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.debug("remote_control_setting_unreadable", path=str(path), error=type(exc).__name__)
        return None
    value = document.get(SETTING_KEY) if isinstance(document, dict) else None
    return value if isinstance(value, bool) else None


def _global_config_file(config_dir: Path, default_dir: Path) -> Path:
    if config_dir == default_dir:
        return default_dir.parent / ".claude.json"
    return config_dir / ".claude.json"


def auto_connects(
    config_dir: Optional[str], project_dir: Optional[str] = None, *, managed_path: Optional[str] = None,
) -> bool:
    default_dir = Path(DEFAULT_CONFIG_DIR).expanduser()
    root = Path(config_dir).expanduser() if config_dir else default_dir
    if project_dir:
        project_claude = Path(project_dir).expanduser() / ".claude"
        if any(_setting_in(project_claude / name) is False for name in ("settings.json", "settings.local.json")):
            return False
    managed = _setting_in(Path(managed_path or MANAGED_SETTINGS_PATH))
    if managed is not None:
        return managed
    user = _setting_in(root / "settings.json")
    if user is None:
        user = _setting_in(_global_config_file(root, default_dir))
    return user is True


def _config_dir_of_pane_env(claude_account: Optional[str]) -> Optional[str]:
    from src.core.account_switch import launch_env

    try:
        env = launch_env.account_env(launch_env._config_path(), claude_account=claude_account, family="claude")
    except (OSError, ValueError) as exc:
        logger.debug("remote_control_account_env_unavailable", error=type(exc).__name__)
        return None
    return env.get(CONFIG_DIR_ENV) or None


def _probed_version() -> Optional[Tuple[int, int, int]]:
    from src.core.claude_rename import detect_claude_version

    now = time.monotonic()
    if _version_cache and now - _version_cache[0][0] < _VERSION_TTL_SECONDS:
        return _version_cache[0][1]
    version = detect_claude_version()
    _version_cache[:] = [(now, version)]
    return version


def carries_remote_control(args: Sequence[str]) -> bool:
    return any(arg == p or arg.startswith(p + "=") for arg in args for p in _CARRIED_PREFIXES)


def _last_name(args: Sequence[str]) -> Optional[str]:
    for i in range(len(args) - 2, -1, -1):
        if args[i] == "--name":
            return args[i + 1]
    return None


def installed_version() -> Optional[Tuple[int, int, int]]:
    return _probed_version()


def launch_config_dir(
    profile_env: Optional[Mapping[str, str]] = None, account_dir: Optional[Callable[[Optional[str]], Optional[str]]] = None,
) -> Optional[str]:
    declared = _launch_config_dir.get()
    return (profile_env or {}).get(CONFIG_DIR_ENV) or (
        declared[0] if declared is not None else (account_dir or _config_dir_of_pane_env)(current_launch_account()))


def add_to_args(
    args: Sequence[str], *, profile_flags: Sequence[str] = (), profile_env: Optional[Mapping[str, str]] = None,
    project_dir: Optional[str] = None,
    account_dir: Optional[Callable[[Optional[str]], Optional[str]]] = None,
    version: Optional[Callable[[], Optional[Tuple[int, int, int]]]] = None,
) -> List[str]:
    out = list(args)
    name = _last_name(out)
    if not name or carries_remote_control(out) or carries_remote_control(profile_flags):
        return out
    if any(flag in out or flag in profile_flags for flag in _ONE_SHOT_FLAGS):
        return out
    if not auto_connects(launch_config_dir(profile_env, account_dir), project_dir):
        return out
    found = (version or _probed_version)()
    if found is None or found < MIN_VERSION:
        return out
    return [*out, f"--remote-control={name}"]
