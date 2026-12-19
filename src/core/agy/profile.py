
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable, Optional

import structlog

from src.config.launch_profiles import AgentDefinition, CustomCommand, LaunchProfile
from src.core.agy.identity import AGY, is_agy_profile
from src.core.agy.install import AGY_HOME_ENV, default_agy_home
from src.core.launch_profiles.store import AlreadyPresent, LaunchProfileError, LaunchProfileStore
from src.core.safe_file_write import SafeFileWriteError, UnsafeFileTargetError, write_private_file

logger = structlog.get_logger()

PROFILE_ID = "agy-default"
PROFILE_LABEL = "antigravity"
SEEDED_MARKER = "agy-profile-seeded"
NATIVE_BINARY = Path.home() / ".local" / "bin" / AGY


def agy_installed(locate: Callable[[str], Optional[str]] = shutil.which, native: Path = NATIVE_BINARY) -> bool:
    if default_agy_home().is_dir():
        return True
    if os.environ.get(AGY_HOME_ENV):
        return False
    return locate(AGY) is not None or (native.is_file() and os.access(native, os.X_OK))


def default_profile() -> LaunchProfile:
    return LaunchProfile(
        id=PROFILE_ID, harness="custom", label=PROFILE_LABEL,
        description="the standard antigravity launch. sign in inside agy.",
        custom_command=CustomCommand(script='agy "$@"'),
        agent=AgentDefinition(process=AGY, rules=AGY, resume="agy --conversation {id}"),
    )


def ensure_agy_profile(config_path: Path, state_dir: Path, *, installed: Optional[bool] = None) -> bool:
    marker = Path(state_dir) / SEEDED_MARKER
    if marker.exists() or not (agy_installed() if installed is None else installed):
        return False
    wrote = False
    try:
        try:
            LaunchProfileStore(config_path).add_unless(default_profile(), is_agy_profile)
            wrote = True
        except AlreadyPresent:
            pass
        write_private_file(Path(state_dir), SEEDED_MARKER, b"1\n", 0o600)
    except (FileNotFoundError, OSError, ValueError, LaunchProfileError, SafeFileWriteError, UnsafeFileTargetError) as exc:
        logger.warning("agy_profile_not_seeded", error=type(exc).__name__)
        return wrote
    if wrote:
        logger.info("agy_profile_seeded", profile_id=PROFILE_ID)
    return wrote
