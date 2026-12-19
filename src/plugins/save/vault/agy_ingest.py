
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import stat as stat_mod
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Optional, Sequence, Tuple

import structlog

from src.plugins.save.vault import constants as K
from src.plugins.save.vault import sidedb
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.ingest import Pacer, SourceError, ingest_file
from src.plugins.save.vault.manifest import FileEntry, Manifest
from src.plugins.sdk.safe_io import readonly_uri

logger = structlog.get_logger()

WAL_SUFFIX = "-wal"
SHM_SUFFIX = "-shm"
JOURNAL_SUFFIX = "-journal"
STAGING_NAME = "agy"


def live_signature(db: Path) -> Tuple[int, int]:
    st = os.stat(db)
    size, mtime = st.st_size, st.st_mtime_ns
    try:
        wal = os.stat(str(db) + WAL_SUFFIX)
    except FileNotFoundError:
        return size, mtime
    return size + wal.st_size, max(mtime, wal.st_mtime_ns)


def stat_pair(path: Path, role: str) -> Tuple[int, int]:
    if role == K.ROLE_AGY_DB:
        return live_signature(path)
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def side_files_exist(db: Path) -> bool:
    return any(os.path.lexists(str(db) + suffix) for suffix in (WAL_SUFFIX, SHM_SUFFIX, JOURNAL_SUFFIX))


def _row_digest(row: Sequence[object]) -> str:
    h = hashlib.sha256()
    for value in row:
        h.update(hashlib.sha256(value).digest() if isinstance(value, (bytes, bytearray)) else repr(value).encode())
    return h.hexdigest()[:16]


def table_facts(db: Path) -> Tuple[int, dict]:
    with closing(sqlite3.connect(readonly_uri(db, extra="&immutable=1"), uri=True)) as conn:
        conn.text_factory = bytes
        names = [r[0].decode("utf-8", "replace") if isinstance(r[0], bytes) else r[0]
                 for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                       "AND upper(coalesce(sql, '')) NOT LIKE 'CREATE VIRTUAL%'")]
        facts = {}
        for name in names:
            quoted = '"' + name.replace('"', '""') + '"'
            count = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
            try:
                digests = [_row_digest(r) for r in conn.execute(f"SELECT * FROM {quoted} LIMIT {K.AGY_DIGEST_ROWS}")]
            except sqlite3.Error:
                digests = []
            facts[name] = [count, digests]
    return sum(c for c, _ in facts.values()), facts


def snapshot_db(source: Path, dest: Path, work: Path) -> None:
    if not side_files_exist(source):
        raw = work / "raw.db"
        before = os.stat(source)
        shutil.copyfile(source, raw)
        after = os.stat(source)
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns) and not side_files_exist(source):
            sidedb.snapshot(raw, dest, deadline_seconds=K.AGY_COPY_SECONDS)
            return
    sidedb.snapshot(source, dest, deadline_seconds=K.AGY_COPY_SECONDS)


def snapshot_closed(source: Path, dest: Path, work: Path) -> None:
    if os.path.lexists(str(source) + JOURNAL_SUFFIX):
        raise sidedb.SnapshotFailed(f"{source.name} has a rollback journal: a write was cut off or is running")
    try:
        if os.lstat(str(source) + WAL_SUFFIX).st_size > 0:
            raise sidedb.SnapshotFailed(f"{source.name} has a write-ahead log with data in it: it is open or was cut off mid-write")
    except FileNotFoundError:
        pass
    raw = work / "raw.db"
    before = os.stat(source)
    shutil.copyfile(source, raw)
    after = os.stat(source)
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise sidedb.SnapshotFailed(f"{source.name} changed while it was copied: something has it open")
    sidedb.snapshot(raw, dest, deadline_seconds=K.AGY_COPY_SECONDS)


def ingest_db(blobs: BlobStore, path: Path, *, home: str, rel: str, staging_root: Path, prior: Optional[FileEntry] = None,
              pace: Optional[Pacer] = None) -> FileEntry:
    st = os.stat(path)
    if not stat_mod.S_ISREG(st.st_mode):
        raise SourceError(f"not a regular file: {path}")
    size, mtime_ns = live_signature(path)
    if prior is not None and prior.size_seen == size and prior.mtime_ns == mtime_ns and all(blobs.has(c.sha256) for c in prior.chunks):
        return prior
    base = Path(staging_root) / STAGING_NAME
    base.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="db-", dir=base))
    try:
        copy = work / "copy.db"
        snapshot_db(path, copy, work)
        entry = ingest_file(blobs, copy, role=K.ROLE_AGY_DB, home=home, rel=rel, pace=pace)
        try:
            rows, tables = table_facts(copy)
            digests = [{"tables": tables}]
        except sqlite3.Error as exc:
            logger.warning("vault_agy_rows_unknown", database=path.name, error=str(exc)[:200])
            rows, digests = K.AGY_ROWS_UNKNOWN, []
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return replace(entry, source_path=str(path), size_seen=size, mtime_ns=mtime_ns, mode=stat_mod.S_IMODE(st.st_mode), lines=rows, digests=digests)


def _differs(old: list, new: list) -> bool:
    try:
        if not isinstance(old[1], list) or not isinstance(new[1], list):
            return False
        return all(a != b for a, b in zip(old[1], new[1])) and bool(old[1]) and bool(new[1])
    except (TypeError, IndexError):
        return False


def _replaced(prior: FileEntry, new: FileEntry) -> bool:
    old = (prior.digests[0].get("tables") if prior.digests and isinstance(prior.digests[0], dict) else None) or {}
    new_t = (new.digests[0].get("tables") if new.digests and isinstance(new.digests[0], dict) else None) or {}
    try:
        common = [t for t in old if t in new_t and old[t][0] > 0 and new_t[t][0] > 0]
        return len(common) >= 2 and all(_differs(old[t], new_t[t]) for t in common)
    except (TypeError, IndexError, KeyError):
        return False


def rows_lost(prior: Optional[FileEntry], new: FileEntry) -> bool:
    if prior is None or prior.role != K.ROLE_AGY_DB or new.role != K.ROLE_AGY_DB or prior.lines < 0:
        return False
    return new.lines < 0 or new.lines < prior.lines or _replaced(prior, new)


def failed_database(unit: str, failures: Sequence[str]) -> bool:
    return any(f.startswith(f"conversations/{unit}.db:") for f in failures)


def lacks_database(plan_has_db: bool, newest: Optional[Manifest]) -> bool:
    return plan_has_db and newest is not None and not any(f.role == K.ROLE_AGY_DB for f in newest.files)
