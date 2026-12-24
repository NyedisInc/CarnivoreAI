
from __future__ import annotations

from pathlib import Path
from typing import Optional

import structlog

from src.config import settings
from src.core.agy import identity, install, profile
from src.core.claude_config.accounts_folder_cache import accounts_root
from src.core.launch_profiles.store import AlreadyPresent, LaunchProfileError, LaunchProfileStore

logger = structlog.get_logger(__name__)

SIGN_IN_FOLDER = "antigravity-sign-in"


def sign_in_folder() -> Path:
    folder = accounts_root() / SIGN_IN_FOLDER
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def prepare(config_path: Path, state_dir: Path) -> Optional[str]:
    home = install.default_agy_home()
    try:
        home.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("agy_home_not_created", error=type(exc).__name__)
    install.ensure_installed(state_dir)
    try:
        LaunchProfileStore(config_path).add_unless(profile.default_profile(), identity.is_agy_profile)
    except AlreadyPresent:
        pass
    except (FileNotFoundError, OSError, ValueError, LaunchProfileError) as exc:
        logger.warning("agy_profile_not_added", error=type(exc).__name__)
    settings.drop_auth_config_cache()
    return identity.agy_profile_id()
