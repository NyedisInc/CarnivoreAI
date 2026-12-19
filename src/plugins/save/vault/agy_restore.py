
from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import structlog

from src.plugins.save.vault import agy_ingest
from src.plugins.save.vault import constants as K
from src.plugins.save.vault import restore
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.ingest import SourceError
from src.plugins.save.vault.manifest import HOME_AGY, FileEntry, Manifest

logger = structlog.get_logger()

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DB_RESTORED, DB_PRESENT, DB_KEPT, DB_MISSING = "restored", "already_present", "kept_existing", "missing"


@dataclass(frozen=True)
class AgyRestore:

    written: List[Path]
    already_present: List[Path]
    transcript_path: Path
    database: str
    existing_rows: Optional[int] = None
    backup_rows: Optional[int] = None


def check_entries(manifest: Manifest, unit: str) -> None:
    if not _UUID.match(unit):
        raise restore.RestoreError(f"{unit!r} is not an agy conversation id")
    brain, store = f"brain/{unit}/", f"conversations/{unit}.db"
    for entry in manifest.files:
        parts = entry.rel.split("/")
        in_brain = entry.rel.startswith(brain) and len(entry.rel) > len(brain) and all(p not in ("", ".", "..") for p in parts)
        if entry.home != HOME_AGY or not (in_brain or entry.rel == store) or (entry.role == K.ROLE_AGY_DB) != (entry.rel == store):
            raise restore.RestoreError(f"{entry.rel}: not a file of agy conversation {unit} (home {entry.home!r}, role {entry.role!r})")
    if not any(e.role in (K.ROLE_TRANSCRIPT, K.ROLE_AGY_DB) for e in manifest.files):
        raise restore.RestoreError("this point holds no agy transcript and no database to put back")


def check_home(home: Path) -> None:
    for sub in ("brain", "conversations"):
        if (home / sub).is_symlink():
            raise restore.RestoreError(f"agy's {sub} folder at {home} is a link, so nothing is written into it")


def plan_destinations(manifest: Manifest, home: Path) -> List[Tuple[FileEntry, Path]]:
    destination = restore.homes_destination({HOME_AGY: home})
    plan = [(e, destination(e)) for e in manifest.files]
    return sorted(plan, key=lambda item: item[0].role == K.ROLE_AGY_DB)


def _database_state(entry: FileEntry, dest: Path) -> Tuple[str, Optional[int]]:
    with tempfile.TemporaryDirectory(prefix="agy-restore-") as tmp:
        copy = Path(tmp) / "copy.db"
        try:
            agy_ingest.snapshot_db(dest, copy, Path(tmp))
        except (SourceError, OSError):
            return "unreadable", None
        if restore.file_matches(copy, entry):
            return "same", None
        try:
            return "differs", agy_ingest.table_facts(copy)[0]
        except sqlite3.Error:
            return "differs", None


def _stale_wal(dest: Path) -> Optional[Path]:
    wal = Path(str(dest) + agy_ingest.WAL_SUFFIX)
    try:
        return wal if os.lstat(wal).st_size > 0 or wal.is_symlink() else None
    except FileNotFoundError:
        return None


def conflicts(plan: List[Tuple[FileEntry, Path]]) -> Tuple[List[Path], str, Optional[int]]:
    found: List[Path] = []
    database = DB_MISSING
    existing: Optional[int] = None
    for entry, dest in plan:
        is_db = entry.role == K.ROLE_AGY_DB
        if dest.is_symlink():
            found.append(dest)
        elif dest.exists():
            if not is_db:
                if not restore.file_matches(dest, entry):
                    found.append(dest)
                continue
            state, existing = _database_state(entry, dest)
            if state == "unreadable":
                found.append(dest)
            database = DB_PRESENT if state == "same" else DB_KEPT
        elif is_db:
            database = DB_RESTORED
            stale = _stale_wal(dest)
            if stale is not None:
                found.append(stale)
    return found, database, existing


def _undo(written: List[Path], made_dirs: List[Path]) -> None:
    for path in written:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.error("agy_restore_undo_failed", path=str(path), error=str(exc))
    for folder in sorted(made_dirs, key=lambda p: len(p.parts), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            pass


def _new_dirs(dest: Path, home: Path) -> List[Path]:
    missing: List[Path] = []
    folder = dest.parent
    while folder != home and not folder.exists():
        missing.append(folder)
        folder = folder.parent
    return list(reversed(missing))


def _link_held(source: Path, dest: Path) -> bool:
    from src.plugins.sdk.blob_codec import PlaceConflict, place_no_clobber

    try:
        place_no_clobber(source, dest, strict=True)
    except PlaceConflict:
        raise restore.RestoreConflict([dest]) from None
    except OSError as exc:
        logger.info("agy_held_database_not_linked", error=str(exc)[:200])
        return False
    return True


def restore_agy_point(blobs: BlobStore, manifest: Manifest, unit: str, home: Path, *, database_source: Optional[Path] = None) -> AgyRestore:
    home = Path(home)
    check_entries(manifest, unit)
    check_home(home)
    plan = plan_destinations(manifest, home)
    clash, database, existing = conflicts(plan)
    if clash:
        raise restore.RestoreConflict(clash)
    written: List[Path] = []
    made: List[Path] = []
    present: List[Path] = []
    try:
        for entry, dest in plan:
            if dest.exists():
                if entry.role == K.ROLE_AGY_DB and database == DB_RESTORED:
                    raise restore.RestoreConflict([dest])
                present.append(dest)
                continue
            made += [d for d in _new_dirs(dest, home) if d not in made]
            if entry.role == K.ROLE_AGY_DB and database_source is not None and _link_held(database_source, dest):
                written.append(dest)
                continue
            restore.write_entry(blobs, entry, dest)
            written.append(dest)
    except BaseException:
        _undo(written, made)
        raise
    main = next((d for e, d in plan if e.role == K.ROLE_TRANSCRIPT), plan[-1][1])
    logger.info("agy_restored", unit=unit, point_id=manifest.point_id, written=len(written), already_present=len(present), database=database)
    mine = next((e.lines for e, _d in plan if e.role == K.ROLE_AGY_DB and e.lines >= 0), None)
    return AgyRestore(written, present, main, database, existing, mine)
