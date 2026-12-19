
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import structlog

from src.plugins.save.vault import constants as K
from src.plugins.save.vault.manifest import Manifest, ManifestError, ManifestStore

logger = structlog.get_logger()


def rows_of(manifest: Manifest) -> Optional[int]:
    return next((f.lines for f in manifest.files if f.role == K.ROLE_AGY_DB), None)


def _marker(store: ManifestStore, unit: str, point_id: str) -> Path:
    return store.unit_dir(unit) / f"{point_id}{K.DBKEPT_SUFFIX}"


def db_kept(store: ManifestStore, unit: str) -> List[str]:
    found = []
    for path in sorted(store.unit_dir(unit).glob(f"*{K.DBKEPT_SUFFIX}")):
        point_id = path.name[: -len(K.DBKEPT_SUFFIX)]
        if point_id in store.point_ids(unit):
            found.append(point_id)
        else:
            path.unlink(missing_ok=True)
    return found


def _release(store: ManifestStore, unit: str, point_id: str) -> None:
    store.keep_path(unit, point_id).unlink(missing_ok=True)
    _marker(store, unit, point_id).unlink(missing_ok=True)


def keep_prior(store: ManifestStore, unit: str, prior: Manifest) -> bool:
    rows = rows_of(prior)
    if rows is None or rows < 0 or store.is_kept(unit, prior.point_id):
        return store.is_kept(unit, prior.point_id)
    compared: Dict[str, int] = {}
    for point_id in db_kept(store, unit):
        try:
            compared[point_id] = max(0, rows_of(store.read(unit, point_id)) or 0)
        except ManifestError:
            logger.warning("vault_agy_kept_point_unreadable", unit=unit, point_id=point_id)
    store.set_kept(unit, prior.point_id)
    _marker(store, unit, prior.point_id).touch()
    compared[prior.point_id] = rows
    if len(compared) > K.AGY_KEEP_MAX:
        fewest = min(compared, key=lambda pid: (compared[pid], pid))
        _release(store, unit, fewest)
        logger.warning("vault_agy_kept_released", unit=unit, released=fewest, rows=compared[fewest])
        if fewest == prior.point_id:
            return False
    logger.warning("vault_agy_database_lost_rows", unit=unit, kept=prior.point_id, rows=rows)
    return True
