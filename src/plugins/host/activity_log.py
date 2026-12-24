
from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List

import structlog

from src.core.db_reuse.thread_connections import ThreadConnections

logger = structlog.get_logger()

KEEP_ROWS = 500
COALESCE_SECONDS = 30.0
_SCHEMA = """CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, cplug_id TEXT NOT NULL, method TEXT NOT NULL,
  permission TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL, bytes INTEGER NOT NULL, count INTEGER NOT NULL)"""
_INDEX = "CREATE INDEX IF NOT EXISTS activity_by_plugin ON activity(cplug_id, id)"
HOT_BUSY_S = 0.2
BUSY_S = 5.0
_ADD = ("INSERT INTO activity(ts, cplug_id, method, permission, target, status, bytes, count) SELECT ?,?,?,?,?,?,?,1 WHERE NOT EXISTS ("
        "SELECT 1 FROM activity WHERE id = (SELECT MAX(id) FROM activity WHERE cplug_id=?) AND method=? AND target=? AND status=? AND ts >= ?)")
_FOLD = ("UPDATE activity SET ts=?, bytes=bytes+?, count=count+1 WHERE id = "
         "(SELECT MAX(id) FROM activity WHERE cplug_id=? AND method=? AND target=? AND status=?)")
_KEYS = ("ts", "method", "permission", "target", "status", "bytes", "count")


def _open(path: Path, busy_s: float = BUSY_S) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=busy_s, isolation_level=None)
    try:
        conn.execute(_SCHEMA)
        conn.execute(_INDEX)
    except sqlite3.Error:
        conn.close()
        raise
    return conn


_RECORD_CONNECTIONS = ThreadConnections(_open)
_HOT_CONNECTIONS = ThreadConnections(lambda path: _open(path, HOT_BUSY_S))


class ActivityLog:

    def __init__(self, state_dir: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(state_dir) / "cplugs" / "activity.db"
        self._clock = clock

    def record(self, cplug_id: str, *, method: str, permission: str, target: str = "", status: str = "ok", size: int = 0,
               hot: bool = False) -> None:
        now = self._clock()
        method, permission, target, status = method[:80], permission[:300], target[:80], status[:64]
        pool = _HOT_CONNECTIONS if hot else _RECORD_CONNECTIONS
        call = (cplug_id, method, target, status)
        try:
            conn = pool.get(self._path)
            added = conn.execute(_ADD, (now, cplug_id, method, permission, target, status, size, *call, now - COALESCE_SECONDS))
            if added.rowcount == 0:
                conn.execute(_FOLD, (now, size, *call))
            elif added.lastrowid % 50 == 0:
                conn.execute("DELETE FROM activity WHERE cplug_id=? AND id <= "
                             "(SELECT id FROM activity WHERE cplug_id=? ORDER BY id DESC LIMIT 1 OFFSET ?)",
                             (cplug_id, cplug_id, KEEP_ROWS))
        except (sqlite3.Error, OSError) as exc:
            pool.discard(self._path)
            logger.warning("cplug_activity_log_failed", cplug=cplug_id, error_type=type(exc).__name__)

    def recent(self, cplug_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        if not self._path.exists():
            return []
        with closing(_open(self._path)) as conn:
            rows = conn.execute("SELECT ts, method, permission, target, status, bytes, count FROM activity "
                                "WHERE cplug_id=? ORDER BY id DESC LIMIT ?", (cplug_id, max(1, min(limit, KEEP_ROWS)))).fetchall()
        return [dict(zip(_KEYS, r)) for r in rows]

    def forget(self, cplug_id: str) -> None:
        if self._path.exists():
            with closing(_open(self._path)) as conn, conn:
                conn.execute("DELETE FROM activity WHERE cplug_id=?", (cplug_id,))
