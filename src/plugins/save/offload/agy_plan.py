
from __future__ import annotations

import os
import stat as stat_mod
from dataclasses import replace
from pathlib import Path
from typing import Optional

from src.plugins.save.vault import constants as K
from src.plugins.save.vault.manifest import HOME_AGY
from src.plugins.save.vault.units import FAMILY_AGY, PlannedFile, UnitPlan

ROLE_AGY_SIDE = "agy_side"
SIDE_SUFFIXES = ("-wal", "-shm")


def with_side_files(plan: UnitPlan) -> UnitPlan:
    db = next((f for f in plan.files if f.role == K.ROLE_AGY_DB), None)
    if plan.family != FAMILY_AGY or db is None:
        return plan
    extra = []
    for suffix in SIDE_SUFFIXES:
        path = Path(str(db.path) + suffix)
        try:
            plain = stat_mod.S_ISREG(os.lstat(path).st_mode)
        except OSError:
            continue
        if plain:
            extra.append(PlannedFile(path, ROLE_AGY_SIDE, HOME_AGY, db.rel + suffix))
    return replace(plan, files=[*plan.files, *extra])


def is_agy(plan: Optional[UnitPlan]) -> bool:
    return plan is not None and plan.family == FAMILY_AGY


def prune_empty_brain(home: Path, conversation_id: str) -> None:
    root = Path(home) / "brain" / conversation_id
    if root.is_symlink() or not root.is_dir():
        return
    for folder in sorted((p for p in root.rglob("*") if p.is_dir() and not p.is_symlink()), key=lambda p: len(p.parts), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            continue
    try:
        root.rmdir()
    except OSError:
        pass
