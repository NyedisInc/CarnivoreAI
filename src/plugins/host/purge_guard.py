
from __future__ import annotations

import errno
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import structlog

from src.core.core_owned_files.registry import is_core_owned

logger = structlog.get_logger()


class PurgeRefused(Exception):
    pass


@dataclass(frozen=True)
class PurgePlan:

    delete: List[Path] = field(default_factory=list)
    kept: List[Path] = field(default_factory=list)


def plan(folder: Path, plugin_id: str) -> PurgePlan:
    if not folder.is_dir():
        return PurgePlan()
    delete: List[Path] = []
    kept: List[Path] = []
    for current, dirs, names in os.walk(folder):
        for name in names:
            path = Path(current) / name
            (kept if is_core_owned(plugin_id, path.relative_to(folder).as_posix()) else delete).append(path)
        delete.extend(Path(current) / d for d in dirs if (Path(current) / d).is_symlink())
    return PurgePlan(sorted(delete), sorted(kept))


def previous(folder: Path, renamed_from: str) -> Optional[Path]:
    return folder.parent / renamed_from if renamed_from and renamed_from != folder.name else None


def plan_with_previous(folder: Path, plugin_id: str, renamed_from: str) -> PurgePlan:
    own, old_folder = plan(folder, plugin_id), previous(folder, renamed_from)
    old = plan(old_folder, renamed_from) if old_folder is not None else PurgePlan()
    return PurgePlan(own.delete + old.delete, own.kept + old.kept)


def purge_previous(folder: Path, renamed_from: str) -> Optional[PurgePlan]:
    old_folder = previous(folder, renamed_from)
    if old_folder is None or not old_folder.is_dir():
        return None
    return purge(old_folder, renamed_from, old_folder.parent)


def _rmdir_if_empty(name: str, parent_fd: int) -> None:
    try:
        os.rmdir(name, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
            raise


def purge(folder: Path, plugin_id: str, plugins_root: Path, key: Optional[str] = None) -> PurgePlan:
    if folder.resolve().parent != plugins_root.resolve() or folder.name != (key or plugin_id):
        raise PurgeRefused(f"{folder} is not the {plugin_id} folder under {plugins_root}")
    carried = plan(folder, plugin_id)
    doomed = set(carried.delete)
    for current, dirs, names, opened in os.fwalk(folder, topdown=False, follow_symlinks=False):
        for name in [*names, *dirs]:
            if Path(current) / name in doomed:
                os.unlink(name, dir_fd=opened)
            elif name in dirs:
                _rmdir_if_empty(name, opened)
    if not carried.kept and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
    if carried.kept:
        logger.warning("cplug_purge_kept_core_files", cplug=plugin_id, kept=[p.name for p in carried.kept])
    return carried
