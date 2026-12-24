
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from typing import Iterable, Optional

import structlog

logger = structlog.get_logger()


def _too_broad(root: str) -> bool:
    return root == os.sep or root == os.path.realpath(os.path.expanduser("~"))


def inside(folder: str, roots: Iterable[str]) -> bool:
    target = os.path.realpath(folder)
    for stored in roots:
        root = os.path.realpath(str(stored))
        if _too_broad(root):
            continue
        if target == root or target.startswith(root.rstrip(os.sep) + os.sep):
            return True
    return False


def in_projects_db(folder: str) -> bool:
    from src.config import settings
    from src.core import db

    try:
        with closing(db.connect(db.db_path_for(settings.get_state_dir()), create=False)) as conn:
            roots = [r[0] for r in conn.execute("SELECT root FROM projects WHERE archived_at IS NULL")]
    except (sqlite3.Error, db.DatastoreUnreadableError, OSError) as exc:
        logger.info("auto_answer_projects_unreadable", error_type=type(exc).__name__)
        return False
    return inside(folder, roots)


def in_agent_slot_db(folder: str) -> bool:
    from src.core.pack.jobs import slot_lookup

    return slot_lookup.live_agent_slot(folder) is not None


def slot_repository_db(folder: str) -> Optional[str]:
    from src.config import settings
    from src.core import db
    from src.core.pack.jobs import slot_lookup
    from src.core.pack.trust_carry import store

    hit = slot_lookup.live_agent_slot(folder)
    top = store.git_top(os.path.realpath(folder)) if hit is not None else None
    if hit is None or top is None or top[0] != hit.slot_path:
        return None
    main = os.path.realpath(store.canonical_root(*top))
    if main == hit.slot_path:
        return None
    try:
        with closing(db.connect(db.db_path_for(settings.get_state_dir()), create=False)) as conn:
            row = conn.execute("SELECT 1 FROM pack_carried_trust WHERE folder = ? AND project_uid = ?", (main, hit.project_uid)).fetchone()
            return main if row is not None and store.carried_op(conn, main) is not None else None
    except (sqlite3.Error, db.DatastoreUnreadableError, OSError) as exc:
        logger.info("auto_answer_slot_repository_unreadable", error_type=type(exc).__name__)
        return None
