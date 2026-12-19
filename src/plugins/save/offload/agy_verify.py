
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

import structlog

from src.plugins.save.offload.agy_plan import ROLE_AGY_SIDE
from src.plugins.save.offload.ledger import Entry
from src.plugins.save.offload.verify import Verified, VerifyFailed, manifest_digest
from src.plugins.save.vault import agy_ingest, restore
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.ingest import SourceError
from src.plugins.save.vault.manifest import FileEntry, Manifest
from src.plugins.save.vault.store import Vault
from src.plugins.save.vault.units import UnitPlan
from src.plugins.sdk.transcript_files import dataless

logger = structlog.get_logger()


def _database_tables(entry: FileEntry) -> Dict[str, list]:
    first = entry.digests[0] if entry.digests and isinstance(entry.digests[0], dict) else {}
    tables = first.get("tables")
    return tables if isinstance(tables, dict) else {}


def check_database(blobs: BlobStore, path: Path, entry: FileEntry, rel: str) -> None:
    if entry.lines < 0 or not _database_tables(entry):
        raise VerifyFailed(f"{rel}: the vault point never counted this database's rows, so it cannot be proven whole")
    work = Path(tempfile.mkdtemp(prefix="agy-verify-"))
    try:
        copy = work / "copy.db"
        try:
            agy_ingest.snapshot_closed(path, copy, work)
        except (SourceError, OSError) as exc:
            raise VerifyFailed(f"{rel}: the database could not be copied to check it ({exc})") from exc
        if not restore.file_matches(copy, entry):
            raise VerifyFailed(f"{rel}: the database on disk is not what the vault point holds (it changed since the point, or the point is another copy)")
        try:
            rows, tables = agy_ingest.table_facts(copy)
        except Exception as exc:  # noqa: BLE001
            raise VerifyFailed(f"{rel}: the database's rows could not be counted to check them ({type(exc).__name__})") from exc
        if rows != entry.lines or tables != _database_tables(entry):
            raise VerifyFailed(f"{rel}: the row counts or digests of the database differ from the vault point's ({rows} rows against {entry.lines})")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def verify_agy_conversation(blobs: BlobStore, plan: UnitPlan, point: Manifest) -> Verified:
    held: Dict[Tuple[str, str], FileEntry] = {(e.home, e.rel): e for e in point.files}
    wanted = {(f.home, f.rel): f for f in plan.files if f.role != ROLE_AGY_SIDE}
    sides = [f for f in plan.files if f.role == ROLE_AGY_SIDE]
    if point.main() is None and not any(e.role == K.ROLE_AGY_DB for e in point.files):
        raise VerifyFailed("the vault point holds neither a transcript nor a database")
    if not set(wanted) <= set(held):
        raise VerifyFailed(f"the files on disk are not all in the vault point ({len(wanted)} on disk, {len(held)} in the point)")
    if not any(f.role == K.ROLE_AGY_DB for f in wanted.values()):
        raise VerifyFailed("the conversation has no database on disk, so a restore could not bring it back whole")
    for key in sorted(set(held) - set(wanted)):
        try:
            restore.verify_entry(blobs, held[key])
        except restore.RestoreError as exc:
            raise VerifyFailed(f"the vault copy of {held[key].rel} (in the point, no longer on disk) is damaged: {exc}") from exc
    total = 0
    stats: Dict[Path, Tuple[int, int]] = {}
    for side in sides:
        try:
            info = os.lstat(side.path)
        except OSError as exc:
            raise VerifyFailed(f"{side.rel}: cannot be read ({exc.strerror or exc})") from exc
        if side.rel.endswith("-wal") and info.st_size > 0:
            raise VerifyFailed(f"{side.rel}: the write-ahead log has bytes in it, so the database is open or was cut off mid-write")
    for key, planned in sorted(wanted.items()):
        entry = held[key]
        try:
            info = os.lstat(planned.path)
        except OSError as exc:
            raise VerifyFailed(f"{planned.rel}: cannot be read ({exc.strerror or exc})") from exc
        if dataless.is_dataless_stat(info):
            raise VerifyFailed(f"{planned.rel}: is an iCloud placeholder, not a file on this disk")
        stats[Path(planned.path)] = (info.st_size, info.st_mtime_ns)
        try:
            restore.verify_entry(blobs, entry)
        except restore.RestoreError as exc:
            raise VerifyFailed(f"the vault copy of {planned.rel} is damaged: {exc}") from exc
        if planned.role == K.ROLE_AGY_DB:
            check_database(blobs, planned.path, entry, planned.rel)
        else:
            if entry.torn_bytes:
                raise VerifyFailed(f"{planned.rel}: the vault left out a torn last line, so it does not hold the whole file")
            if not restore.file_matches(planned.path, entry):
                raise VerifyFailed(f"{planned.rel}: the file on disk does not match the vault point")
        total += info.st_size
    after: List[str] = [str(p) for p, stat in stats.items() if _changed(p, stat)]
    if after:
        raise VerifyFailed(f"{Path(after[0]).name}: changed while it was being checked: something still has it open")
    for side in sides:
        info = os.lstat(side.path)
        if side.rel.endswith("-wal") and info.st_size > 0:
            raise VerifyFailed(f"{side.rel}: the write-ahead log has bytes in it, so the database is open or was cut off mid-write")
        total += info.st_size
        stats[Path(side.path)] = (info.st_size, info.st_mtime_ns)
    logger.info("offload_verified_agy", conversation_id=plan.unit, point_id=point.point_id, files=len(stats), point_files=len(held), bytes=total)
    return Verified(point.point_id, manifest_digest(point), len(stats), len(held), total, point.raw_bytes(), stats)


def _changed(path: Path, before: Tuple[int, int]) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return True
    return (info.st_size, info.st_mtime_ns) != before


def side_log_is_empty(database: Path) -> bool:
    if os.path.lexists(str(database) + "-journal"):
        return False
    try:
        return os.lstat(str(database) + "-wal").st_size == 0
    except FileNotFoundError:
        return True
    except OSError:
        return False


def held_database_matches(vault: Vault, entry: Entry) -> bool:
    from src.plugins.save.offload import agy_live
    from src.plugins.save.vault.manifest import ManifestError

    if entry.family != "agy" or not entry.holding_dir:
        return True
    try:
        point = vault.manifests.read(entry.unit, entry.point_id)
    except ManifestError:
        return False
    db = next((e for e in point.files if e.role == K.ROLE_AGY_DB), None)
    if db is None:
        return True
    held = Path(entry.holding_dir) / db.home / db.rel
    if not os.path.lexists(held):
        return True
    if not side_log_is_empty(held):
        return False
    holders = agy_live.open_holders([held, Path(str(held) + "-wal"), Path(str(held) + "-shm")])
    if holders is None or holders:
        return False
    try:
        check_database(vault.blobs, held, db, db.rel)
    except VerifyFailed:
        return False
    return True
