
from __future__ import annotations

import filecmp
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Protocol, Tuple

import structlog

from src.plugins.save.offload import agy_verify, alerts
from src.plugins.save.offload import constants as C
from src.plugins.save.offload.ledger import Entry, Ledger
from src.plugins.save.offload.ledger import LedgerUnreadable
from src.plugins.save.offload.verify import VerifyFailed
from src.plugins.save.vault import agy_restore, restore
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.manifest import HOME_AGY, FileEntry, Manifest
from src.plugins.save.vault.store import Vault
from src.plugins.sdk import vault_agy

logger = structlog.get_logger()

Plan = List[Tuple[FileEntry, Path]]


class OffloadRecord(Protocol):

    ledger: Ledger
    entry: Entry

    def held_path(self, file: FileEntry) -> Optional[Path]:
        pass


class RestoreOutcome(Protocol):

    status: str
    detail: str
    conflicts: List[str]
    written: int
    already_present: int
    bytes: int
    notes: List[str]


class Statuses(Protocol):

    WRITTEN: str
    ALREADY_PRESENT: str
    CONFLICT: str
    FAILED: str
    WOULD_WRITE: str


def _agy_home(homes: Dict[str, Path]) -> Path:
    return Path(homes.get(HOME_AGY) or vault_agy.agy_home())


def _held(offload: Optional[OffloadRecord], entry: FileEntry) -> Optional[Path]:
    return offload.held_path(entry) if offload is not None else None


def restore_agy(vault: Vault, point: Manifest, homes: Dict[str, Path], offload: Optional[OffloadRecord], out: RestoreOutcome, *, dry_run: bool, statuses: Statuses) -> RestoreOutcome:
    home = _agy_home(homes)
    unit = point.unit
    try:
        agy_restore.check_entries(point, unit)
        agy_restore.check_home(home)
        plan = agy_restore.plan_destinations(point, home)
        clash, database, _existing = agy_restore.conflicts(plan)
    except (restore.RestoreError, OSError) as exc:
        out.status, out.detail = statuses.FAILED, str(exc)[:300]
        return out
    out.notes.append(f"database: {database}")
    out.already_present = sum(1 for _e, dest in plan if os.path.lexists(dest))
    if database == agy_restore.DB_KEPT and _owner_put_the_held_copy_in_place(offload, plan):
        out.status = statuses.ALREADY_PRESENT
        if not dry_run:
            _settle(offload, plan, vault, out, statuses)
        return out
    if database == agy_restore.DB_KEPT:
        db_dest = next(d for e, d in plan if e.role == K.ROLE_AGY_DB)
        out.status, out.conflicts = statuses.CONFLICT, [str(db_dest)]
        out.detail = f"a different database is already at {db_dest}; nothing of this conversation was written, so it is not restored (the offloaded copy stays in holding and in the vault, and the entry says conflict)"[:300]
        if _held_log_has_bytes(offload, plan):
            alerts.add_held_newer(offload.ledger.state_dir, offload.entry.conversation_id, now=time.time())
            out.detail = "a newer held copy of the database was left in holding: its log holds a write the database file lacks; see docs/offload-runbook.md, A newer held copy"
        return out
    if clash:
        out.status, out.conflicts = statuses.CONFLICT, [str(p) for p in clash]
        out.detail = f"a different file is already at {out.conflicts[0]}; nothing of this conversation was written"[:300]
        return out
    todo = [e for e, dest in plan if not os.path.lexists(dest)]
    if dry_run:
        out.status, out.written = (statuses.WOULD_WRITE if todo else statuses.ALREADY_PRESENT), len(todo)
        return out
    try:
        if offload is not None and todo:
            offload.ledger.update(unit, state=C.STATE_RESTORING)
        done = agy_restore.restore_agy_point(vault.blobs, point, unit, home, database_source=_usable_held_database(vault, plan, offload, database))
    except restore.RestoreConflict as exc:
        out.status, out.conflicts = statuses.CONFLICT, [str(p) for p in exc.paths]
        out.detail = f"a different file appeared while restoring; nothing of this conversation was left written: {exc}"[:300]
        return out
    except (restore.RestoreError, OSError, LedgerUnreadable) as exc:
        logger.warning("offload_agy_restore_failed", conversation_id=unit, point_id=point.point_id, error_type=type(exc).__name__, error=str(exc)[:300])
        out.status, out.detail = statuses.FAILED, f"{str(exc)[:300]}; nothing of this conversation was left written"
        return out
    if done.database == agy_restore.DB_KEPT:
        db_dest = next(d for e, d in plan if e.role == K.ROLE_AGY_DB)
        out.status, out.conflicts = statuses.CONFLICT, [str(db_dest)]
        out.detail = f"a different database appeared at {db_dest} while restoring; it was kept, the held copy was not removed, and the entry says conflict"[:300]
        return out
    out.written, out.already_present = len(done.written), len(done.already_present)
    out.bytes = sum(e.length for e, dest in plan if str(dest) in {str(p) for p in done.written})
    out.status = statuses.WRITTEN if done.written else statuses.ALREADY_PRESENT
    out.notes = [n for n in out.notes if not n.startswith("database:")] + [f"database: {done.database}"]
    logger.info("offload_agy_restored", conversation_id=unit, point_id=point.point_id, written=out.written, database=done.database)
    if offload is not None:
        _settle(offload, plan, vault, out, statuses)
    return out



def _usable_held_database(vault: Vault, plan: Plan, offload: Optional[OffloadRecord], database: str) -> Optional[Path]:
    if offload is None or database != agy_restore.DB_RESTORED:
        return None
    entry = next((e for e, _d in plan if e.role == K.ROLE_AGY_DB), None)
    held = _held(offload, entry) if entry is not None else None
    return held if held is not None and agy_verify.side_log_is_empty(held) and _held_database_is_the_points(vault, held, entry) else None


def _held_equals_disk(held: Path, dest: Path) -> bool:
    try:
        return agy_verify.side_log_is_empty(held) and filecmp.cmp(held, dest, shallow=False)
    except OSError:
        return False


def _held_database_is_the_points(vault: Vault, held: Path, entry: FileEntry) -> bool:
    try:
        agy_verify.check_database(vault.blobs, held, entry, entry.rel)
    except VerifyFailed:
        return False
    return True


def _held_log_has_bytes(offload: Optional[OffloadRecord], plan: Plan) -> bool:
    entry = next((e for e, _d in plan if e.role == K.ROLE_AGY_DB), None)
    held = _held(offload, entry) if offload is not None and entry is not None else None
    return held is not None and not agy_verify.side_log_is_empty(held)


def _owner_put_the_held_copy_in_place(offload: Optional[OffloadRecord], plan: Plan) -> bool:
    if offload is None or any(not os.path.lexists(dest) for _e, dest in plan):
        return False
    entry, dest = next(((e, d) for e, d in plan if e.role == K.ROLE_AGY_DB), (None, None))
    held = _held(offload, entry) if entry is not None else None
    try:
        return held is not None and agy_verify.side_log_is_empty(held) and filecmp.cmp(held, dest, shallow=False)
    except OSError:
        return False


def _settle(offload: OffloadRecord, plan: Plan, vault: Vault, out: RestoreOutcome, statuses: Statuses) -> None:
    from src.plugins.save.offload import restore_chain  # noqa: PLC0415

    conv = offload.entry.conversation_id
    left: List[str] = []
    for entry, dest in plan:
        held = _held(offload, entry)
        if held is None:
            continue
        if entry.role == K.ROLE_AGY_DB:
            if agy_verify.side_log_is_empty(held) and (_held_database_is_the_points(vault, held, entry) or _held_equals_disk(held, dest)):
                for suffix in ("", "-wal", "-shm"):
                    Path(str(held) + suffix).unlink(missing_ok=True)
            else:
                left.append(str(held))
        elif restore_chain.begins_with_file(dest, held):
            held.unlink()
        else:
            left.append(str(held))
    if left:
        if any(Path(p).suffix == ".db" for p in left):
            alerts.add_held_newer(offload.ledger.state_dir, conv, now=time.time())
            out.notes.append(f"held_newer: {left[0]}")
            out.detail = "a newer held copy of the database was left in holding (it differs from the backup copy); the backup copy was restored; see docs/offload-runbook.md, A newer held copy"
        offload.ledger.update(conv, state=C.STATE_FAILED, error=f"{len(left)} held file(s) are not provably on disk again and were left in holding: {left[0]}",
                              error_code=statuses.FAILED, error_path=left[0])
        out.notes.append(f"held_left: {left[0]}")
        return
    if offload.entry.holding_dir:
        restore_chain.prune_empty(Path(offload.entry.holding_dir))
    offload.ledger.remove(conv)
    alerts.clear_held_newer(offload.ledger.state_dir, conv, now=time.time())
