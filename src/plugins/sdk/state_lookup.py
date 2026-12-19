
from __future__ import annotations

from pathlib import Path

from src.config import platform_dirs
from src.core import product_identity


def default_state_dir() -> Path:
    chosen = product_identity.env_value("STATE_DIR")
    if chosen:
        return Path(chosen).expanduser()
    root = platform_dirs.data_root()
    current = root / product_identity.STATE_DIR_NAME
    for legacy_name in product_identity.LEGACY_STATE_DIR_NAMES:
        legacy = root / legacy_name
        if not current.exists() and legacy.exists():
            return legacy
    return current
