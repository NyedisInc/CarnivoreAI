
from __future__ import annotations

import os
import time
from pathlib import Path
import re
import stat
from typing import Dict, FrozenSet, List, Optional, Tuple

import structlog

from src.core.retention import constants as K
from src.core.retention import scratch_owner as owner
from src.core.retention.errors import PartialClearError, ProtectedPathError
from src.core.retention.paths import RetentionPaths
from src.core.retention.report import SKIPPED, Action

logger = structlog.get_logger()
UUID_NAME = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
TASK = "scratch"
OP = "clear_scratch"


def _under(path: Path, root: Path) -> bool:
    try:
        return root.resolve() in path.resolve().parents
    except OSError:
        return False


def _latest_change(folder: Path) -> float:
    newest = 0.0
    for dirpath, dirs, files in os.walk(folder, followlinks=False):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(dirpath, d))]:
            try:
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
            except OSError:
                continue
    return newest


def _size(folder: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(folder, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                continue
    return total


class _Facts:

    def __init__(self, paths: RetentionPaths) -> None:
        self.paths, self.live = paths, paths.live_sessions()
        self._owner: Optional[Tuple[Optional[owner.OwnerEvidence], str]] = None
        self._open: Optional[Tuple[Optional[FrozenSet[str]]]] = None

    def owner(self) -> Tuple[Optional[owner.OwnerEvidence], str]:
        if self._owner is None:
            self._owner = owner.gather(self.live, self.paths.conversation_book())
        return self._owner

    def open_now(self, root: Path) -> Optional[FrozenSet[str]]:
        if self._open is None:
            self._open = (self.paths.open_folders(root),)
        return self._open[0]


def _device(path: Path) -> int:
    return os.lstat(path).st_dev


def _mount_inside(scratchpad: Path, root: Path) -> Optional[str]:
    try:
        home = _device(root)
        if _device(scratchpad) != home:
            return "kept: a disk is mounted on it"
        for dirpath, dirs, _files in os.walk(scratchpad, followlinks=False):
            for name in dirs:
                if _device(Path(dirpath) / name) != home:
                    return "kept: a disk is mounted inside it"
    except OSError:
        return "kept: a folder inside could not be checked for a mounted disk"
    return None


def _kind(name: str) -> str:
    if owner.NUMBERED_FOLDER.match(name):
        return "numbered"
    return "uuid" if UUID_NAME.match(name) else "other"


def _refusal(session: Path, root: Path, facts: _Facts, idle_hours: int, now: float) -> Optional[str]:
    scratchpad = session / K.SCRATCH_SUBDIR
    if scratchpad.is_symlink() or session.is_symlink() or not _under(scratchpad, root):
        return "refused: path does not resolve under the scratch root"
    if _kind(session.name) == "other":
        return "kept: owner unknown, folder name not recognized"
    evidence, why = facts.owner()
    reason = owner.refusal(session.name, evidence, why)
    if reason is not None:
        return reason
    open_now = facts.open_now(root)
    if open_now is None:
        return "kept: could not check for open files"
    if f"{session.parent.name}/{session.name}" in open_now:
        return "kept: a process has a file open in it"
    reason = _mount_inside(scratchpad, root)
    if reason is not None:
        return reason
    if now - _latest_change(session) < idle_hours * 3600:
        return f"changed in the last {idle_hours} hours"
    return None


def plan(paths: RetentionPaths, idle_hours: int, now: Optional[float] = None) -> List[Action]:
    root = paths.scratch_root
    if root is None or not root.is_dir() or root.is_symlink():
        return []
    now = time.time() if now is None else now
    facts = _Facts(paths)
    if facts.live is None:
        logger.warning("retention_scratch_registry_unknown")
    actions: List[Action] = []
    kept_bytes: Dict[str, int] = {}
    for project in sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink()):
        for session in sorted(s for s in project.iterdir() if s.is_dir() or s.is_symlink()):
            scratchpad = session / K.SCRATCH_SUBDIR
            if not (scratchpad.is_dir() or scratchpad.is_symlink()):
                continue
            reason = _refusal(session, root, facts, idle_hours, now)
            if reason is None and not any(scratchpad.iterdir()):
                continue
            if reason is None:
                actions.append(Action(TASK, OP, scratchpad, None, _size(scratchpad), detail="session is over and idle"))
            elif reason.startswith("refused"):
                actions.append(Action(TASK, OP, scratchpad, None, None, status=SKIPPED, detail=reason))
            elif not scratchpad.is_symlink() and any(scratchpad.iterdir()):
                size = _size(scratchpad)
                actions.append(Action(TASK, OP, scratchpad, None, size, status=SKIPPED, detail=reason))
                kept_bytes[reason] = kept_bytes.get(reason, 0) + size
    if kept_bytes:
        logger.info("retention_scratch_kept", bytes_by_reason=kept_bytes, total_bytes=sum(kept_bytes.values()))
    return actions


def _before_open(path: Path) -> None:
    pass


def _open_dir(name: str, dir_fd: Optional[int]) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)


def _open_chain(root: Path, scratchpad: Path) -> int:
    try:
        parts = scratchpad.relative_to(root).parts
    except ValueError as exc:
        raise ProtectedPathError(f"{scratchpad} is not under {root}") from exc
    fd, shown = _open_dir(str(root), None), root
    try:
        for part in parts:
            shown = shown / part
            _before_open(shown)
            nxt = _open_dir(part, fd)
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def _clear_dir(dir_fd: int, dev: int, shown: Path, failures: List[Tuple[Path, str]]) -> bool:
    empty = True
    for name in sorted(os.listdir(dir_fd)):
        entry = shown / name
        try:
            if stat.S_ISDIR(os.lstat(name, dir_fd=dir_fd).st_mode):
                _before_open(entry)
                child = _open_dir(name, dir_fd)
                try:
                    if os.fstat(child).st_dev != dev:
                        raise ProtectedPathError(f"{entry} is on another disk")
                    if not _clear_dir(child, dev, entry, failures):
                        empty = False
                        continue
                finally:
                    os.close(child)
                os.rmdir(name, dir_fd=dir_fd)
            else:
                os.unlink(name, dir_fd=dir_fd)
        except (OSError, ProtectedPathError) as exc:
            failures.append((entry, str(exc)))
            empty = False
    return empty


def apply(action: Action, paths: RetentionPaths, idle_hours: int, now: Optional[float] = None) -> str:
    root, scratchpad = paths.scratch_root, action.source
    if root is None or scratchpad.name != K.SCRATCH_SUBDIR:
        raise ProtectedPathError(f"{scratchpad} is not a scratchpad")
    reason = _refusal(scratchpad.parent, root, _Facts(paths), idle_hours, time.time() if now is None else now)
    if reason is not None:
        raise ProtectedPathError(f"{scratchpad}: {reason}")
    fd = _open_chain(root, scratchpad)
    try:
        dev = _device(root)
        if os.fstat(fd).st_dev != dev:
            raise ProtectedPathError(f"{scratchpad} is on another disk")
        total = len(os.listdir(fd))
        failures: List[Tuple[Path, str]] = []
        _clear_dir(fd, dev, scratchpad, failures)
    finally:
        os.close(fd)
    removed = total - len({f[0].relative_to(scratchpad).parts[0] for f in failures})
    logger.info("retention_scratch_cleared", scratchpad=str(scratchpad), entries=removed, failed=len(failures))
    if failures:
        path, error = failures[0]
        raise PartialClearError(f"removed {removed} of {total} entries; {len(failures)} failed, first at {path}: {error}")
    return f"removed {removed} entries, no drive copy (throwaway)"
