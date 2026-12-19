
from __future__ import annotations

import errno
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Collection, Dict, Iterable, Optional, Set, Tuple, Union

import structlog

from src.core.stuck import constants as C

logger = structlog.get_logger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS stuck_announced (
  session_uuid TEXT NOT NULL, key TEXT NOT NULL, seen_at TEXT NOT NULL, PRIMARY KEY (session_uuid, key)
);
"""

Spawn = Callable[[Callable[[], None]], None]


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _failure_code(exc: Exception) -> str:
    named = getattr(exc, "sqlite_errorname", None)
    if isinstance(named, str):
        return named
    code = getattr(exc, "errno", None)
    return errno.errorcode.get(code, "") if isinstance(code, int) else ""


def _spawn_daemon(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="stuck-announced-write", daemon=True).start()


class AnnouncedStore:

    def __init__(self, path: Union[Path, Callable[[], Path]], *, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), spawn: Optional[Spawn] = None) -> None:
        self._path_of = path if callable(path) else (lambda: Path(path))
        self._clock, self._now, self._spawn = clock, now, spawn or _spawn_daemon
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()
        self._table: Optional[Dict[Tuple[str, str], datetime]] = None
        self._retry_at = 0.0
        self._ops: list = []
        self._writing = False
        self._reported: Dict[str, Tuple[str, str]] = {}

    def keys_for(self, session_uuid: str) -> Optional[Set[str]]:
        table = self._loaded()
        if table is None:
            return None
        oldest = self._now() - timedelta(days=C.EXPECTED_RETENTION_DAYS)
        with self._lock:
            return {key for (uuid, key), seen in table.items() if uuid == session_uuid and seen >= oldest}

    def remember(self, session_uuid: str, keys: Iterable[str], at: datetime) -> None:
        table = self._loaded()
        if table is None:
            return
        with self._lock:
            oldest = self._now() - timedelta(days=C.EXPECTED_RETENTION_DAYS)
            for key in [k for k, seen in table.items() if k[0] == session_uuid and seen < oldest]:
                del table[key]
            held = sum(1 for uuid, _key in table if uuid == session_uuid)
            fresh = []
            for key in keys:
                known = (session_uuid, key) in table
                if known and at - table[(session_uuid, key)] < C.EXPECTED_TOUCH_INTERVAL:
                    continue
                if not known:
                    if held >= C.EXPECTED_MAX_PER_SESSION:
                        continue
                    held += 1
                fresh.append(key)
            for key in fresh:
                table[(session_uuid, key)] = at
            self._bound(table, session_uuid)
            fresh = [k for k in fresh if (session_uuid, k) in table]
            if fresh:
                self._ops.append(("put", session_uuid, tuple(fresh), at))
        self._kick()

    def forget(self, session_uuid: str, keys: Iterable[str]) -> None:
        table = self._loaded()
        gone = [k for k in keys if table is not None and (session_uuid, k) in table]
        if not gone:
            return
        with self._lock:
            for key in gone:
                table.pop((session_uuid, key), None)
            self._ops.append(("del", session_uuid, tuple(gone), None))
        self._kick()

    def prune_missing(self, existing: Collection[str]) -> int:
        table = self._loaded()
        if table is None:
            return 0
        with self._lock:
            gone = {uuid for (uuid, _key) in table if uuid not in existing}
            for key in [k for k in table if k[0] in gone]:
                del table[key]
            for uuid in gone:
                self._ops.append(("drop", uuid, (), None))
        self._kick()
        return len(gone)

    @staticmethod
    def _bound(table: Dict[Tuple[str, str], datetime], session_uuid: str) -> None:
        mine = sorted((k for k in table if k[0] == session_uuid), key=lambda k: table[k], reverse=True)
        for key in mine[C.EXPECTED_MAX_PER_SESSION:]:
            del table[key]
        for key in sorted(table, key=lambda k: table[k], reverse=True)[C.EXPECTED_MAX_ENTRIES:]:
            del table[key]

    def _loaded(self) -> Optional[Dict[Tuple[str, str], datetime]]:
        with self._lock:
            if self._table is not None:
                return self._table
            if self._clock() < self._retry_at:
                return None
        try:
            table = self._read(Path(self._path_of()))
        except (sqlite3.Error, OSError, ValueError) as exc:
            with self._lock:
                self._retry_at = self._clock() + C.EXPECTED_RETRY_SECONDS
            self._report("stuck_announced_unreadable", exc)
            return None
        self._reported.pop("stuck_announced_unreadable", None)
        with self._lock:
            if self._table is None:
                self._table = table
            return self._table

    @staticmethod
    def _read(path: Path) -> Dict[Tuple[str, str], datetime]:
        if not path.exists():
            return {}
        try:
            with closing(sqlite3.connect(path, timeout=0.0)) as conn:
                rows = conn.execute("SELECT session_uuid, key, seen_at FROM stuck_announced").fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return {}
            raise
        return {(r[0], r[1]): datetime.fromisoformat(r[2]) for r in rows}

    def _kick(self) -> None:
        with self._lock:
            if self._writing or not self._ops:
                return
            self._writing = True
        try:
            self._spawn(self._flush)
        except (RuntimeError, OSError) as exc:
            with self._lock:
                self._writing = False
            self._report("stuck_announced_write_failed", exc)

    def _report(self, event: str, exc: Exception) -> None:
        kind, code = type(exc).__name__, _failure_code(exc)
        if self._reported.get(event) != (kind, code):
            self._reported[event] = (kind, code)
            logger.warning(event, error_type=kind, error_code=code)

    def _flush(self) -> None:
        try:
            with self._lock:
                batch, self._ops = self._ops, []
            try:
                self._write(batch)
                self._reported.pop("stuck_announced_write_failed", None)
            except (sqlite3.Error, OSError) as exc:
                with self._lock:
                    self._ops = batch + self._ops
                self._report("stuck_announced_write_failed", exc)
        finally:
            with self._lock:
                self._writing = False

    def _write(self, batch: list) -> None:
        with self._io_lock:
            path = Path(self._path_of())
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path, timeout=C.EXPECTED_BUSY_SECONDS)) as conn:
                conn.executescript(_SCHEMA)
                with conn:
                    for op, uuid, keys, at in batch:
                        if op == "put":
                            conn.executemany("INSERT INTO stuck_announced (session_uuid, key, seen_at) VALUES (?,?,?) "
                                             "ON CONFLICT(session_uuid, key) DO UPDATE SET seen_at = excluded.seen_at",
                                             [(uuid, k, _iso(at)) for k in keys])
                        elif op == "del":
                            conn.executemany("DELETE FROM stuck_announced WHERE session_uuid = ? AND key = ?", [(uuid, k) for k in keys])
                        else:
                            conn.execute("DELETE FROM stuck_announced WHERE session_uuid = ?", (uuid,))
                    self._bound_file(conn)

    def _bound_file(self, conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM stuck_announced WHERE seen_at < ?", (_iso(self._now() - timedelta(days=C.EXPECTED_RETENTION_DAYS)),))
        conn.execute("DELETE FROM stuck_announced WHERE rowid IN (SELECT rowid FROM (SELECT rowid, row_number() OVER "
                     "(PARTITION BY session_uuid ORDER BY seen_at DESC) AS n FROM stuck_announced) WHERE n > ?)", (C.EXPECTED_MAX_PER_SESSION,))
        conn.execute("DELETE FROM stuck_announced WHERE rowid NOT IN (SELECT rowid FROM stuck_announced ORDER BY seen_at DESC LIMIT ?)",
                     (C.EXPECTED_MAX_ENTRIES,))


def _state_file() -> Path:
    from src.config import settings

    return Path(settings.get_state_dir()) / C.EXPECTED_DB_NAME


_STORE = AnnouncedStore(_state_file)


def default_store() -> AnnouncedStore:
    return _STORE
