
from __future__ import annotations

import os
from pathlib import Path
from typing import Tuple

import structlog

from src.core.plugin_registry.plugin_layout import LEGACY_CODE_DIR_NAME, code_root
from src.core.skills.kinds import KIND_CPLUG
from src.core.skills.ledger import InstallLedger
from src.core.skills.ledger_types import InstalledItem, InstallTarget

logger = structlog.get_logger()


def _resolved(target: InstallTarget, state_dir: Path) -> InstallTarget:
    path = Path(target.path)
    if os.path.lexists(path) or path.parent != Path(state_dir) / LEGACY_CODE_DIR_NAME:
        return target
    live = code_root(state_dir, path.name)
    if live == path or not os.path.lexists(live):
        return target
    return InstallTarget(install_id=target.install_id, harness=target.harness, path=str(live))


def live_targets(
    ledger: InstallLedger, row: InstalledItem, state_dir: Path
) -> Tuple[InstallTarget, ...]:
    targets = ledger.targets(row.install_id)
    if row.kind != KIND_CPLUG:
        return targets
    fixed = tuple(_resolved(t, state_dir) for t in targets)
    if fixed == targets:
        return targets
    logger.info("cplug_target_path_healed", install_id=row.install_id, item_id=row.item_id)
    return ledger.replace_targets(row.install_id, fixed)
