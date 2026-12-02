
from __future__ import annotations

from typing import Any, Dict, List

from src.plugins.host import forget_install, identity, runtime
from src.plugins.host import state as owner_state
from src.plugins.sdk.manifest import ID_PATTERN


def install_dir_bytes(host: runtime.Host, uuid: str) -> int:
    folder = identity.data_dir(host.state_dir, uuid)
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) if folder.is_dir() else 0


def unloaded_install_row(host: runtime.Host, record: identity.InstallRecord) -> Dict[str, Any]:
    size = install_dir_bytes(host, record.uuid)
    row: Dict[str, Any] = {"id": record.name, "enabled": False, "storage_bytes": size, "runtime": "sidecar",
                           "publisher": record.catalog_id.partition("/")[0], "name": record.name,
                           "forgettable": forget_install.is_forgettable(host.state_dir, record)}
    if identity.removal_of(host.state_dir, record.name) is not None:
        return {**row, "state": "removed"}
    return {**row, "state": "unavailable", "detail": "not_loaded"}


def orphans(host: runtime.Host) -> List[Dict[str, Any]]:
    root = host.state_dir / owner_state.STATE_DIR_NAME
    shipped = {d.id for d in runtime.definitions()} | {d.id for d in runtime.listed()} | runtime.renamed_ids()
    rows = []
    if root.is_dir():
        for folder in sorted(p for p in root.iterdir() if p.is_dir() and ID_PATTERN.match(p.name) and p.name not in shipped and p.name not in identity.HOST_WORDS):
            size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
            rows.append({"id": folder.name, "state": "removed", "enabled": False, "storage_bytes": size})
    try:
        held = [r for r in identity.installs(host.state_dir) if r.name not in shipped]
        rows.extend(unloaded_install_row(host, r) for r in held)
    except identity.LedgerUnreadable:
        pass
    return rows
