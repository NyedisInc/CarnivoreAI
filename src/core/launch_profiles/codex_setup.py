
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import structlog

from src.config import settings
from src.config.launch_profiles import LaunchProfile
from src.core.app_alerts import constants as AK
from src.core.app_alerts import service as alert_service
from src.core.launch_profiles.store import LaunchProfileError, LaunchProfileStore
from src.core.launch_wrappers.family_defaults import unique_id
from src.core.sessions.codex_update import find_installed_codex

logger = structlog.get_logger(__name__)

CODEX_INSTALL_KIND = "codex"

BREW_INSTALL_COMMAND = "brew install --cask codex"

NPM_INSTALL_COMMAND = "npm install -g @openai/codex"

SCRIPT_INSTALL_COMMAND = "curl -fsSL https://chatgpt.com/codex/install.sh | sh"

_NPM_CANDIDATES = ("/opt/homebrew/bin/npm", "/usr/local/bin/npm")

_BREW_CANDIDATES = ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")

INSTALL_READY_ALERT_KEY = "codex.install.ready"
INSTALL_READY_TITLE_KEY = "app_alert.codex_install.ready.title"
INSTALL_READY_DETAIL_KEY = "app_alert.codex_install.ready.detail"

WATCH_POLL_SECONDS = 2.0
WATCH_MAX_SECONDS = 900.0

_watch_tasks: Dict[str, asyncio.Task] = {}


@dataclass(frozen=True)
class EnsureCodexProfilesResult:

    installed: bool
    binary: Optional[str]
    created: Tuple[str, ...]
    basic_profile_id: Optional[str]
    yolo_profile_id: Optional[str]
    profiles_ready: bool
    install_command: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "installed": self.installed,
            "binary": self.binary,
            "created": list(self.created),
            "basic_profile_id": self.basic_profile_id,
            "yolo_profile_id": self.yolo_profile_id,
            "profiles_ready": self.profiles_ready,
            "install_command": self.install_command,
        }


def _has_brew(which: Callable[[str], Optional[str]] = shutil.which) -> bool:
    if which("brew"):
        return True
    return any(os.path.isfile(p) and os.access(p, os.X_OK) for p in _BREW_CANDIDATES)


def recommended_codex_install_command(
    *,
    which: Callable[[str], Optional[str]] = shutil.which,
    platform: str = sys.platform,
) -> str:
    if platform == "darwin" and _has_brew(which):
        return BREW_INSTALL_COMMAND
    if which("npm") or any(os.path.isfile(p) and os.access(p, os.X_OK) for p in _NPM_CANDIDATES):
        return NPM_INSTALL_COMMAND
    return SCRIPT_INSTALL_COMMAND


def find_codex_profile_ids(profiles: Sequence[LaunchProfile]) -> Tuple[Optional[str], Optional[str]]:
    basic_id: Optional[str] = None
    yolo_id: Optional[str] = None
    for profile in profiles:
        if profile.harness != "codex":
            continue
        if profile.permissions == "skip_all":
            if yolo_id is None:
                yolo_id = profile.id
        elif basic_id is None:
            basic_id = profile.id
    return basic_id, yolo_id


def ensure_codex_profiles(
    config_path: Path,
    *,
    finder: Optional[Callable[[], Optional[str]]] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    platform: str = sys.platform,
) -> EnsureCodexProfilesResult:
    install_command = recommended_codex_install_command(which=which, platform=platform)
    binary = (finder or find_installed_codex)()
    store = LaunchProfileStore(config_path)
    try:
        profiles = store.list()
    except (FileNotFoundError, OSError, ValueError, LaunchProfileError):
        profiles = []
    basic_id, yolo_id = find_codex_profile_ids(profiles)
    if binary is None:
        return EnsureCodexProfilesResult(
            installed=False,
            binary=None,
            created=(),
            basic_profile_id=basic_id,
            yolo_profile_id=yolo_id,
            profiles_ready=False,
            install_command=install_command,
        )

    created: List[str] = []
    taken = {p.id for p in profiles}
    has_codex_default = any(p.harness == "codex" and p.default for p in profiles)

    if basic_id is None:
        new_basic_id = unique_id("codex-default", taken)
        taken.add(new_basic_id)
        basic_profile = LaunchProfile(
            id=new_basic_id,
            harness="codex",
            label="codex",
            description="the standard codex launch. edit it to change what new codex sessions run.",
            default=not has_codex_default,
            permissions="harness_default",
            shell_profile=True,
        )
        store.put(basic_profile)
        basic_id = new_basic_id
        has_codex_default = True
        created.append(new_basic_id)

    if yolo_id is None:
        new_yolo_id = unique_id("codex-yolo", taken)
        taken.add(new_yolo_id)
        yolo_profile = LaunchProfile(
            id=new_yolo_id,
            harness="codex",
            label="codex yolo",
            description="codex with all permission checks skipped (--yolo).",
            default=False,
            permissions="skip_all",
            shell_profile=True,
        )
        store.put(yolo_profile)
        yolo_id = new_yolo_id
        created.append(new_yolo_id)

    if created:
        settings.drop_auth_config_cache()
        logger.info("codex_launch_profiles_ensured", created=created, binary=binary)

    return EnsureCodexProfilesResult(
        installed=True,
        binary=binary,
        created=tuple(created),
        basic_profile_id=basic_id,
        yolo_profile_id=yolo_id,
        profiles_ready=basic_id is not None and yolo_id is not None,
        install_command=install_command,
    )


def ensure_codex_profiles_best_effort(config_path: Path) -> None:
    if not Path(config_path).expanduser().exists():
        return
    try:
        ensure_codex_profiles(Path(config_path).expanduser())
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "codex_launch_profiles_boot_setup_failed",
            error=str(exc),
            error_type=type(exc).__name__,
        )


def _lookup_session(manager: Any, session_id: str) -> Any:
    registry = getattr(manager, "_registry", None)
    return registry.get_session(session_id) if registry is not None else None


def live_codex_install_session(manager: Any) -> Optional[Tuple[str, Optional[str]]]:
    if manager is None or not hasattr(manager, "_sidecars"):
        return None
    session_id = manager._sidecars.install_session_for(CODEX_INSTALL_KIND)
    if not session_id:
        return None
    session = _lookup_session(manager, session_id)
    if session is None:
        return None
    tmux_name = getattr(session, "tmux_session", None)
    return session_id, tmux_name


def codex_setup_status(
    config_path: Path,
    *,
    manager: Any = None,
    finder: Optional[Callable[[], Optional[str]]] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    platform: str = sys.platform,
) -> Dict[str, Any]:
    binary = (finder or find_installed_codex)()
    installed = binary is not None
    install_command = recommended_codex_install_command(which=which, platform=platform)
    try:
        profiles = LaunchProfileStore(config_path).list()
    except (FileNotFoundError, OSError, ValueError, LaunchProfileError):
        profiles = []
    basic_id, yolo_id = find_codex_profile_ids(profiles)
    live = live_codex_install_session(manager)
    return {
        "installed": installed,
        "binary": binary,
        "install_command": install_command,
        "profiles_ready": installed and basic_id is not None and yolo_id is not None,
        "basic_profile_id": basic_id,
        "yolo_profile_id": yolo_id,
        "install_in_progress": live is not None,
        "install_session_id": live[0] if live else None,
        "install_tmux_session": live[1] if live else None,
    }


async def watch_codex_install(
    session_id: str,
    config_path: Path,
    manager: Any,
    *,
    finder: Optional[Callable[[], Optional[str]]] = None,
    poll_seconds: float = WATCH_POLL_SECONDS,
    max_seconds: float = WATCH_MAX_SECONDS,
) -> bool:
    locate = finder or find_installed_codex
    deadline = time.monotonic() + max_seconds
    while True:
        binary = await asyncio.to_thread(locate)
        if binary is not None:
            result = await asyncio.to_thread(ensure_codex_profiles, config_path, finder=lambda: binary)
            alert_service.raise_alert(
                INSTALL_READY_ALERT_KEY,
                source="self_check",
                severity=AK.SEV_INFO,
                title_key=INSTALL_READY_TITLE_KEY,
                detail_key=INSTALL_READY_DETAIL_KEY,
                params={"binary": binary, "created_count": len(result.created)},
                auto_resolve=False,
            )
            logger.info("codex_install_watcher_ready", session_id=session_id, binary=binary, created=list(result.created))
            return True
        if time.monotonic() >= deadline:
            logger.info("codex_install_watcher_timeout", session_id=session_id)
            return False
        if manager is not None and getattr(manager, "_registry", None) is not None and _lookup_session(manager, session_id) is None:
            binary = await asyncio.to_thread(locate)
            if binary is not None:
                result = await asyncio.to_thread(ensure_codex_profiles, config_path, finder=lambda: binary)
                alert_service.raise_alert(
                    INSTALL_READY_ALERT_KEY,
                    source="self_check",
                    severity=AK.SEV_INFO,
                    title_key=INSTALL_READY_TITLE_KEY,
                    detail_key=INSTALL_READY_DETAIL_KEY,
                    params={"binary": binary, "created_count": len(result.created)},
                    auto_resolve=False,
                )
                return True
            logger.info("codex_install_watcher_session_gone", session_id=session_id)
            return False
        await asyncio.sleep(poll_seconds)


def start_install_watcher(session_id: str, config_path: Path, manager: Any) -> asyncio.Task:
    task = asyncio.create_task(watch_codex_install(session_id, config_path, manager))
    _watch_tasks[session_id] = task
    task.add_done_callback(lambda _t, sid=session_id: _watch_tasks.pop(sid, None))
    return task
