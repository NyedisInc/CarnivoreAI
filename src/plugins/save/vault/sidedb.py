
from __future__ import annotations

import shutil
import time
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import structlog

from src.plugins.sdk.safe_io import READONLY_TIMEOUT_LONG_S, connect_readonly
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.ingest import Pacer, SourceError, ingest_file
from src.plugins.save.vault.manifest import HOME_STATE, FileEntry

logger = structlog.get_logger()


class SnapshotFailed(SourceError):
    pass


_BUSY, _LOCKED = 5, 6


def snapshot(source: Path, dest: Path, *, deadline_seconds: Optional[float] = None) -> None:
    started = time.monotonic()

    def progress(status: int, _remaining: int, _total: int) -> None:
        if status in (_BUSY, _LOCKED) and deadline_seconds is not None and time.monotonic() - started > deadline_seconds:
            raise sqlite3.OperationalError(f"the copy took longer than {deadline_seconds:g} seconds (the database may be locked); it is tried again later")

    try:
        busy = READONLY_TIMEOUT_LONG_S if deadline_seconds is None else min(READONLY_TIMEOUT_LONG_S, deadline_seconds)
        with closing(connect_readonly(source, timeout=busy)) as live, closing(sqlite3.connect(str(dest))) as copy:
            live.backup(copy, pages=-1, progress=None if deadline_seconds is None else progress, sleep=0.05 if deadline_seconds is not None else 0.25)
            verdict = copy.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error as exc:
        dest.unlink(missing_ok=True)
        raise SnapshotFailed(f"online backup of {source.name} failed: {exc}") from exc
    if not verdict or verdict[0] != "ok":
        dest.unlink(missing_ok=True)
        raise SnapshotFailed(f"the copy of {source.name} failed its integrity check: {verdict}")


def ingest_databases(blobs: BlobStore, staging: Path, state_dir: Path, databases: Sequence[Tuple[str, Path]],
                     pace: Optional[Pacer] = None) -> List[FileEntry]:
    staging.mkdir(parents=True, exist_ok=True)
    entries: List[FileEntry] = []
    try:
        for name, path in databases:
            copy = staging / f"{len(entries)}-{name}"
            try:
                rel = path.relative_to(state_dir).as_posix()
            except ValueError:
                rel = name
            try:
                snapshot(path, copy)
                entry = ingest_file(blobs, copy, role=K.ROLE_SIDE_DB, home=HOME_STATE, rel=rel, pace=pace)
            except (SourceError, FileNotFoundError) as exc:
                logger.error("vault_side_database_skipped", database=name, error=str(exc))
                continue
            entries.append(replace(entry, source_path=str(path), size_seen=-1, mtime_ns=0, mode=0o600))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return entries
