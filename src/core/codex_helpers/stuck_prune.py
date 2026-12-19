
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

import structlog

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import repair
from src.core.codex_helpers.repair_state import RepairState

logger = structlog.get_logger(__name__)


def _stamped(folder: Path) -> List[Tuple[datetime, Path]]:
    prefix, found = folder.name + K.STUCK_INFIX, []
    for path in folder.parent.glob(prefix + "*"):
        stamp = repair.stamp_time(path.name[len(prefix):])
        if stamp is None:
            continue
        if path.is_dir() and not path.is_symlink():
            found.append((stamp, path))
    return sorted(found, key=lambda pair: (pair[0], pair[1].name))


def prune_stuck(binary: str, *, journal: Optional[RepairState] = None) -> int:
    folder = repair.cask_bin_folder(binary)
    if folder is None:
        return 0
    try:
        found = _stamped(folder)
    except OSError as exc:
        logger.warning("codex_repair_stuck_scan_failed", folder=str(folder), error=str(exc))
        return 0
    pending = journal.pending_swap() if journal is not None else None
    skip = {str(pending.get("aside", ""))} if pending else set()
    removed = 0
    for _stamp, path in found[:max(len(found) - K.STUCK_KEEP, 0)]:
        if str(path) in skip:
            continue
        repair.remove_own_copy(path, "stuck_pruned")
        removed += 0 if path.exists() else 1
    if removed:
        logger.info("codex_repair_stuck_pruned", folder=str(folder), removed=removed)
    return removed
