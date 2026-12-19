
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

import structlog

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import repair
from src.core.codex_helpers.install_kind import Install
from src.core.codex_helpers.repair_state import RepairState

logger = structlog.get_logger(__name__)

Copier = Callable[[Path, Path], None]


class SnapshotError(OSError):
    pass


@dataclass(frozen=True)
class Snapshot:

    backup: Path
    package_root: Path
    native_root: Optional[Path]
    link: Path
    link_target: str
    version: Optional[str]
    target: str
    at: float = 0.0

    def to_entry(self) -> dict:
        return {"package_root": str(self.package_root), "native_root": str(self.native_root or ""), "backup": str(self.backup),
                "link": str(self.link), "link_target": self.link_target, "version": self.version or "", "target": self.target, "at": repr(self.at)}

    @classmethod
    def from_entry(cls, entry: dict) -> "Snapshot":
        return cls(Path(entry["backup"]), Path(entry["package_root"]), Path(entry["native_root"]) if entry["native_root"] else None,
                   Path(entry["link"]), entry["link_target"], entry["version"] or None, entry["target"],
                   journal_number(entry.get("at")))


def journal_number(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def default_copier(src: Path, dst: Path) -> None:
    try:
        done = subprocess.run(["/bin/cp", "-cR", str(src), str(dst)], capture_output=True, check=False,
                              timeout=K.NPM_INSTALL_TIMEOUT_SECONDS, cwd=K.NEUTRAL_CWD)
        if done.returncode == 0:
            return
        logger.info("codex_npm_clone_fell_back", src=str(src), error=done.stderr.decode(errors="replace")[-200:])
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("codex_npm_clone_fell_back", src=str(src), error=str(exc))
    if dst.exists():
        repair.remove_own_copy(dst, "clone_fallback")
    shutil.copytree(src, dst, symlinks=True, copy_function=shutil.copy2)


def native_package_root(info: Install) -> Optional[Path]:
    if info.native_dir is None or info.package_root is None or info.package_root in info.native_dir.parents:
        return None
    return info.native_dir.parents[2]


def _new_backup_folder(lib: Path, stamp: str) -> Path:
    for number in range(1, K.BACKUP_NAME_TRIES + 1):
        folder = lib / f"{K.BACKUP_PREFIX}{stamp}{'' if number == 1 else f'.{number}'}"
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            continue
    raise FileExistsError(f"{K.BACKUP_NAME_TRIES} safety copies of {stamp} already exist")


def take(info: Install, version: Optional[str], target: str, journal: Optional[RepairState], *, copier: Copier = default_copier,
         now: Callable[[], datetime] = datetime.now,
         clock: Callable[[], float] = time.time) -> Snapshot:
    if info.package_root is None or info.npm_root is None or info.bin_dir is None:
        raise SnapshotError("not an npm install")
    if journal is not None:
        journal.refresh_npm()
        if journal.pending_npm() is not None:
            raise SnapshotError("an earlier install is still being settled")
    link = info.bin_dir / "codex"
    native = native_package_root(info)
    try:
        link_target = os.readlink(link)
    except OSError as exc:
        raise SnapshotError(f"the codex link {link} could not be read: {exc}") from exc
    try:
        backup = _new_backup_folder(info.npm_root.parent, repair.stamp_text(now()))
    except OSError as exc:
        raise SnapshotError(f"the safety copy could not be made: {exc}") from exc
    try:
        copier(info.package_root, backup / "package")
        if native is not None:
            copier(native, backup / "native")
    except OSError as exc:
        repair.remove_own_copy(backup, "snapshot_failed")
        raise SnapshotError(f"the safety copy could not be made: {exc}") from exc
    snap = Snapshot(backup, info.package_root, native, link, link_target, version, target, clock())
    if journal is not None and not journal.begin_npm(snap.to_entry()):
        repair.remove_own_copy(backup, "journal_failed")
        raise SnapshotError("the install journal could not be written")
    return snap


def _put_back(live: Path, saved: Path, backup: Path) -> None:
    if not saved.exists():
        return
    if os.path.lexists(live):
        os.rename(live, backup / f"discarded-{saved.name}-{uuid.uuid4().hex[:8]}")
    live.parent.mkdir(parents=True, exist_ok=True)
    os.rename(saved, live)


def ensure_link(snap: Snapshot) -> None:
    if os.path.exists(snap.link):
        return
    snap.link.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(snap.link):
        os.unlink(snap.link)
    os.symlink(snap.link_target, snap.link)


def has_copy(snap: Snapshot) -> bool:
    return (snap.backup / ("native" if snap.native_root else "package")).is_dir()


def restore(snap: Snapshot, journal: Optional[RepairState], *, damaged: Callable[[], bool]) -> bool:
    if not has_copy(snap):
        logger.error("codex_npm_backup_missing", backup=str(snap.backup))
        return False
    saved = [(snap.package_root, snap.backup / "package")] + ([(snap.native_root, snap.backup / "native")] if snap.native_root else [])
    try:
        for live, copy in saved:
            _put_back(live, copy, snap.backup)
        ensure_link(snap)
    except OSError as exc:
        logger.error("codex_npm_restore_failed", backup=str(snap.backup), error=str(exc))
        return False
    if damaged():
        logger.error("codex_npm_restored_copy_damaged", package=str(snap.package_root), version=snap.version, backup=str(snap.backup))
        return False
    _drop_set_aside(snap.backup)
    if journal is not None:
        journal.end_npm()
    logger.warning("codex_npm_restored", package=str(snap.package_root), version=snap.version)
    return True


def _drop_set_aside(backup: Path) -> None:
    for leftover in backup.glob("discarded-*"):
        repair.remove_own_copy(leftover, "npm_discarded")
    if not any((backup / name).exists() for name in ("package", "native")):
        repair.remove_own_copy(backup, "npm_backup_used")


def _backups(npm_root_parent: Path) -> List[Path]:
    found = []
    for path in npm_root_parent.glob(K.BACKUP_PREFIX + "*"):
        text, _dot, number = path.name[len(K.BACKUP_PREFIX):].partition(".")
        stamp = repair.stamp_time(text)
        if stamp is not None and (number.isdecimal() or not number) and path.is_dir() and not path.is_symlink():
            found.append((stamp, int(number or 1), path))
    return [p for _s, _n, p in sorted(found)]


def prune(lib: Path, journal: Optional[RepairState], *, keep: int) -> int:
    entry = journal.pending_npm() if journal is not None else None
    found = [path for path in _backups(lib) if entry is None or path != Path(entry["backup"])]
    copies = [path for path in found if any((path / name).is_dir() for name in ("package", "native"))]
    removed = 0
    for old in [path for path in found if path not in copies] + copies[:-keep]:
        repair.remove_own_copy(old, "npm_backup_pruned")
        removed += 0 if old.exists() else 1
    return removed


def finish(snap: Snapshot, journal: Optional[RepairState]) -> int:
    if journal is not None:
        journal.end_npm()
    _drop_set_aside(snap.backup)
    return prune(snap.backup.parent, journal, keep=K.STUCK_KEEP)


def sweep_staging(*, temp_dir: Optional[str] = None, now: Callable[[], float] = time.time) -> int:
    root = Path(temp_dir or tempfile.gettempdir())
    removed = 0
    try:
        for path in root.glob(K.STAGING_DIR_PREFIX + "*"):
            if path.is_dir() and not path.is_symlink() and now() - path.stat().st_mtime > K.STAGING_SWEEP_SECONDS:
                repair.remove_own_copy(path, "npm_staging_sweep")
                removed += 0 if path.exists() else 1
    except OSError as exc:
        logger.warning("codex_npm_staging_sweep_failed", root=str(root), error=str(exc))
    return removed
