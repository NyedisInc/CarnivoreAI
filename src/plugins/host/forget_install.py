
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, Set

import structlog

from src.core.db import DatastoreError, connect, db_path_for
from src.core.plugin_health.presence import GONE, UNREADABLE, folder_presence
from src.core.skills.ledger import InstallLedger
from src.core.skills.ledger_types import GLOBAL_PROJECT_PATH, SCOPE_GLOBAL
from src.plugins.host import identity, install_folder, sideload, sideload_git, sidecar_registry
from src.plugins.host import state as owner_state

logger = structlog.get_logger()

STORE_ERRORS = (OSError, sqlite3.Error, DatastoreError, identity.LedgerUnreadable, owner_state.StateWriteFailed,
                sideload.SideloadRefused)


class ForgetRefused(Exception):

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def measured_presence(state_dir: Path, record: identity.InstallRecord) -> Set[str]:
    folders = {sideload.code_root_of(state_dir, record.name), install_folder.deciding_folder(state_dir, record.catalog_id)}
    return {folder_presence(f) for f in folders}


def is_forgettable(state_dir: Path, record: identity.InstallRecord) -> bool:
    return sidecar_registry.find(record.name) is None and measured_presence(state_dir, record) == {GONE}


def _require_gone(state_dir: Path, record: identity.InstallRecord) -> None:
    seen = measured_presence(state_dir, record)
    if UNREADABLE in seen:
        raise ForgetRefused(409, "folder_unreadable", f"{record.name}: a folder cannot be read right now, so it is not known to be gone")
    if seen != {GONE}:
        raise ForgetRefused(409, "folder_present", f"{record.name} still has a folder; remove the plugin instead")


def _drop_ledger_row(state_dir: Path, item_id: str) -> None:
    path = db_path_for(state_dir)
    if not path.exists():
        return
    conn = connect(path, create=False)
    try:
        ledger = InstallLedger(conn)
        row = ledger.find(item_id, SCOPE_GLOBAL, GLOBAL_PROJECT_PATH)
        if row is not None:
            ledger.delete(row.install_id)
    finally:
        conn.close()


def forget(state_dir: Path, name: str) -> Dict[str, object]:
    try:
        record = identity.lookup(state_dir, name)
    except identity.LedgerUnreadable as exc:
        raise ForgetRefused(503, "forget_failed", "the install ledger could not be read") from exc
    if record is None:
        raise ForgetRefused(404, "forget_unknown", f"{name} is not an installed plugin")
    if sidecar_registry.find(name) is not None:
        raise ForgetRefused(409, "plugin_loaded", f"{name} is loaded; remove it instead of forgetting it")
    _require_gone(state_dir, record)
    data = identity.data_dir(state_dir, record.uuid)
    try:
        _drop_ledger_row(state_dir, record.catalog_id)
        if sideload.is_local(record.catalog_id):
            sideload.forget(state_dir, name)
            sideload_git.forget(state_dir, name)
        owner_state.forget(state_dir, name)
        identity.release_install(state_dir, name)
        removed = _remove_if_empty(data)
    except STORE_ERRORS as exc:
        logger.error("plugin_forget_failed", plugin=name, error_type=type(exc).__name__)
        raise ForgetRefused(503, "forget_failed", f"{name} could not be fully forgotten; try again") from exc
    logger.info("plugin_forgotten", plugin=name, data_folder_removed=removed)
    return {"forgot": name, "data_folder_removed": removed}


def _remove_if_empty(folder: Path) -> bool:
    try:
        folder.rmdir()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True
