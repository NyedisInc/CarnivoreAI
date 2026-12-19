
from __future__ import annotations

import os
import pwd
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, FrozenSet, Optional, Set

import structlog

from src.core.retention import constants as K
from src.core.retention.scratch_owner import ConversationBook

logger = structlog.get_logger()


@dataclass(frozen=True)
class RetentionPaths:

    state_dir: Path
    rollback_dir: Path
    menubar_log_dir: Path
    drive_root: Path
    is_mount: Callable[[Path], bool] = os.path.ismount
    scratch_root: Optional[Path] = None
    live_sessions: Callable[[], Optional[Set[str]]] = lambda: None
    conversation_book: Callable[[], Optional[ConversationBook]] = lambda: None
    open_folders: Callable[[Path], Optional[FrozenSet[str]]] = lambda _root: frozenset()


def real_home() -> Path:
    try:
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        return Path.home()


def _is_real_state_dir(state_dir: Path, base: Path) -> bool:
    from src.config.platform_dirs import data_root_for_home
    from src.core import product_identity

    root = data_root_for_home(base)
    for name in (product_identity.STATE_DIR_NAME, *product_identity.LEGACY_STATE_DIR_NAMES):
        try:
            if os.path.samefile(state_dir, root / name):
                return True
        except OSError:
            continue
    return False


_isolation_logged = False


def default_paths(state_dir: Path, home: Optional[Path] = None) -> RetentionPaths:
    global _isolation_logged
    base = home or real_home()
    if not _is_real_state_dir(state_dir, base):
        if not _isolation_logged:
            _isolation_logged = True
            logger.warning("retention_isolated_roots", state_dir=str(state_dir),
                           detail="not this user's own Carnivore state folder: housekeeping touches only its own folders")
        private = state_dir / "retention-isolated"
        return RetentionPaths(state_dir=state_dir, rollback_dir=private / "rollback", menubar_log_dir=private / "logs",
                              drive_root=private / "no-drive", scratch_root=None)
    override = os.environ.get(K.ROLLBACK_ENV)
    rollback = Path(override).expanduser() if override else base.joinpath(*K.ROLLBACK_HOME_REL)
    from src.core.attention.registry_index import live_session_uuids
    from src.core.retention.scratch_book import build_book
    from src.core.retention.scratch_owner import open_folders
    from src.plugins.sdk.transcript_files import projects_roots_with_profiles

    def book() -> Optional[ConversationBook]:
        from src.core.db_rename.legacy import readable_db_path

        return build_book(readable_db_path(state_dir), projects_roots_with_profiles(base / ".claude" / "projects"))

    return RetentionPaths(
        state_dir=state_dir,
        rollback_dir=rollback,
        menubar_log_dir=base.joinpath(*K.MENUBAR_LOG_HOME_REL),
        drive_root=Path(K.DRIVE_ROOT),
        scratch_root=Path(K.SCRATCH_ROOT_TEMPLATE.format(uid=os.getuid())),
        live_sessions=live_session_uuids,
        conversation_book=book,
        open_folders=open_folders,
    )
