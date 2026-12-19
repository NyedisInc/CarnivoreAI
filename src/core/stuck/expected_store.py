
from __future__ import annotations

import dataclasses
import enum
import fcntl
import os
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Collection, Dict, Iterable, List, Optional, Tuple, Union

import structlog

from src.core.stuck import constants as C
from src.core.stuck.model import StuckItem, iso_second

logger = structlog.get_logger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS stuck_expected (
  session_uuid TEXT NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL, since TEXT,
  created_at TEXT NOT NULL, last_matched_at TEXT NOT NULL, PRIMARY KEY (session_uuid, key)
);
"""


class ExpectedStoreError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExpectedMark:

    session_uuid: str
    key: str
    kind: str
    detail: str
    since: Optional[str]
    last_matched_at: datetime


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class ExpectedStore:

    def __init__(self, path: Union[Path, Callable[[], Path]], *, clock: Callable[[], float] = time.monotonic,
                 spawn: Optional[Callable[[Callable[[], None]], None]] = None) -> None:
        self._path_of = path if callable(path) else (lambda: Path(path))
        self._clock = clock
        self._spawn = spawn or _spawn_daemon
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()
        self._table: Optional[Dict[Tuple[str, str], ExpectedMark]] = None
        self._retry_at = 0.0
        self._pending: Dict[Tuple[str, str], datetime] = {}
        self._flushing = False
        self._touch_retry_at = 0.0

    def marks_for(self, session_uuid: str) -> Optional[Dict[str, ExpectedMark]]:
        table = self._loaded()
        if table is None:
            return None
        oldest = datetime.now(timezone.utc) - timedelta(days=C.EXPECTED_RETENTION_DAYS)
        return {mark.key: mark for (uuid, _key), mark in list(table.items()) if uuid == session_uuid and mark.last_matched_at >= oldest}

    def mark(self, session_uuid: str, item: StuckItem, at: datetime) -> None:
        stamp = _iso(at)
        self._write(lambda conn: (
            conn.execute("INSERT INTO stuck_expected (session_uuid, key, kind, detail, since, created_at, last_matched_at) VALUES (?,?,?,?,?,?,?) "
                         "ON CONFLICT(session_uuid, key) DO UPDATE SET last_matched_at = excluded.last_matched_at",
                         (session_uuid, item.key, item.kind, item.detail, iso_second(item.since), stamp, stamp)),
            self._bound(conn, session_uuid, at)))

    def unmark(self, session_uuid: str, key: str) -> bool:
        removed: List[int] = []
        self._write(lambda conn: removed.append(
            conn.execute("DELETE FROM stuck_expected WHERE session_uuid = ? AND key = ?", (session_uuid, key)).rowcount))
        return bool(removed and removed[0])

    def touch(self, session_uuid: str, keys: Iterable[str], at: datetime) -> None:
        marks = self.marks_for(session_uuid) or {}
        stale = [k for k in keys if k in marks and at - marks[k].last_matched_at >= C.EXPECTED_TOUCH_INTERVAL]
        with self._lock:
            for key in stale:
                self._pending[(session_uuid, key)] = at
                if self._table is not None and (session_uuid, key) in self._table:
                    self._table[(session_uuid, key)] = dataclasses.replace(self._table[(session_uuid, key)], last_matched_at=at)
            due = bool(self._pending) and not self._flushing and self._clock() >= self._touch_retry_at
            if due:
                self._flushing = True
        if due:
            try:
                self._spawn(self._flush_pending)
            except (RuntimeError, OSError) as exc:
                with self._lock:
                    self._flushing = False
                    self._touch_retry_at = self._clock() + C.EXPECTED_RETRY_SECONDS
                logger.warning("stuck_expected_touch_failed", error_type=type(exc).__name__)

    def _flush_pending(self) -> None:
        try:
            with self._lock:
                batch = dict(self._pending)
            rows = [(_iso(at), uuid, key) for (uuid, key), at in batch.items()]
            try:
                self._write(lambda conn: conn.executemany(
                    "UPDATE stuck_expected SET last_matched_at = ? WHERE session_uuid = ? AND key = ?", rows), log=False)
            except ExpectedStoreError as exc:
                with self._lock:
                    self._touch_retry_at = self._clock() + C.EXPECTED_RETRY_SECONDS
                logger.warning("stuck_expected_touch_failed", error_type=type(exc.__cause__ or exc).__name__)
                return
            with self._lock:
                for key, at in batch.items():
                    if self._pending.get(key) == at:
                        del self._pending[key]
        finally:
            with self._lock:
                self._flushing = False

    def prune_missing(self, existing: Collection[str]) -> int:
        gone = {uuid for (uuid, _key) in (self._loaded() or {}) if uuid not in existing}
        if not gone:
            return 0
        self._write(lambda conn: conn.executemany("DELETE FROM stuck_expected WHERE session_uuid = ?", [(u,) for u in gone]))
        return len(gone)

    def _loaded(self) -> Optional[Dict[Tuple[str, str], ExpectedMark]]:
        with self._lock:
            if self._table is not None:
                return self._table
            now = self._clock()
            if now < self._retry_at:
                return None
        path = Path(self._path_of())
        try:
            table = self._read(path, wait=0.0)
        except (sqlite3.Error, OSError, ValueError) as exc:
            table, lock_busy = self._heal_after(path, exc)
            if table is None:
                soon = _is_busy(exc) or lock_busy
                with self._lock:
                    self._retry_at = now + (C.EXPECTED_BUSY_RETRY_SECONDS if soon else C.EXPECTED_RETRY_SECONDS)
                if soon:
                    logger.debug("stuck_expected_busy", error_type=type(exc).__name__)
                else:
                    logger.warning("stuck_expected_unreadable", error_type=type(exc).__name__)
                return None
        with self._lock:
            if self._table is None:
                self._table = table
            return self._table

    def _heal_after(self, path: Path, exc: BaseException) -> Tuple[Optional[Dict[Tuple[str, str], ExpectedMark]], bool]:
        if not _is_damaged(exc):
            return None, False
        outcome = _aside(path, 0.0)
        if outcome is not _Aside.DONE:
            return None, outcome is _Aside.BUSY
        try:
            return self._read(path, wait=0.0), False
        except (sqlite3.Error, OSError, ValueError):
            return None, False

    @staticmethod
    def _read(path: Path, wait: float = C.EXPECTED_BUSY_SECONDS) -> Dict[Tuple[str, str], ExpectedMark]:
        if not path.exists():
            return {}
        try:
            with closing(sqlite3.connect(path, timeout=wait)) as conn:
                rows = conn.execute("SELECT session_uuid, key, kind, detail, since, last_matched_at FROM stuck_expected").fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return {}
            raise
        return {(r[0], r[1]): ExpectedMark(r[0], r[1], r[2], r[3], r[4], datetime.fromisoformat(r[5])) for r in rows}

    def _write(self, apply: Callable[[sqlite3.Connection], object], *, log: bool = True) -> None:
        with self._io_lock:
            path = Path(self._path_of())
            try:
                try:
                    self._run(path, apply)
                except sqlite3.DatabaseError as exc:
                    if not (_is_damaged(exc) and _set_aside(path)):
                        raise
                    self._run(path, apply)
            except (sqlite3.Error, OSError) as exc:
                if log:
                    logger.warning("stuck_expected_write_failed", error_type=type(exc).__name__)
                raise ExpectedStoreError("the expected marks could not be saved") from exc
            try:
                fresh: Optional[Dict[Tuple[str, str], ExpectedMark]] = self._read(path)
            except (sqlite3.Error, OSError, ValueError):
                fresh = None
            with self._lock:
                self._table = fresh

    @staticmethod
    def _run(path: Path, apply: Callable[[sqlite3.Connection], object]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=C.EXPECTED_BUSY_SECONDS)) as conn:
            conn.executescript(_SCHEMA)
            with conn:
                apply(conn)

    @staticmethod
    def _bound(conn: sqlite3.Connection, session_uuid: str, at: datetime) -> None:
        conn.execute("DELETE FROM stuck_expected WHERE last_matched_at < ?", (_iso(at - timedelta(days=C.EXPECTED_RETENTION_DAYS)),))
        conn.execute("DELETE FROM stuck_expected WHERE session_uuid = ? AND key NOT IN (SELECT key FROM stuck_expected WHERE session_uuid = ? "
                     "ORDER BY last_matched_at DESC, created_at DESC LIMIT ?)", (session_uuid, session_uuid, C.EXPECTED_MAX_PER_SESSION))
        conn.execute("DELETE FROM stuck_expected WHERE rowid NOT IN (SELECT rowid FROM stuck_expected "
                     "ORDER BY last_matched_at DESC, created_at DESC LIMIT ?)", (C.EXPECTED_MAX_ENTRIES,))


def _spawn_daemon(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="stuck-expected-touch", daemon=True).start()


_DAMAGE_CODES = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})
_LOCK_POLL_SECONDS = 0.01


class _Aside(enum.Enum):

    DONE = "done"
    BUSY = "busy"
    FAILED = "failed"


def _is_damaged(exc: BaseException) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    return isinstance(exc, sqlite3.DatabaseError) and isinstance(code, int) and (code & 0xFF) in _DAMAGE_CODES


def _is_busy(exc: BaseException) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    return isinstance(exc, sqlite3.OperationalError) and isinstance(code, int) and (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _still_damaged(path: Path, wait: float = C.EXPECTED_BUSY_SECONDS) -> bool:
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(path, timeout=wait)) as conn:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'stuck_expected'").fetchone():
                conn.execute("SELECT count(*) FROM stuck_expected").fetchone()
        ExpectedStore._read(path, wait)
    except sqlite3.Error as exc:
        return _is_damaged(exc)
    except ValueError:
        return False
    return False


def _take_lock(handle: int, wait: float = C.EXPECTED_BUSY_SECONDS) -> bool:
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(_LOCK_POLL_SECONDS)


def _set_aside(path: Path, wait: float = C.EXPECTED_BUSY_SECONDS) -> bool:
    return _aside(path, wait) is _Aside.DONE


def _aside(path: Path, wait: float) -> "_Aside":
    lock_path = path.with_name(path.name + ".lock")
    try:
        handle = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        logger.warning("stuck_expected_set_aside_failed", error_type=type(exc).__name__)
        return _Aside.FAILED
    try:
        if not _take_lock(handle, wait):
            logger.warning("stuck_expected_set_aside_failed", error_type="LockBusy")
            return _Aside.BUSY
        if not _still_damaged(path, wait):
            return _Aside.DONE
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = path.with_name(path.name + C.EXPECTED_DAMAGED_SUFFIX + stamp)
        try:
            os.replace(path, target)
        except OSError as exc:
            logger.warning("stuck_expected_set_aside_failed", error_type=type(exc).__name__)
            return _Aside.FAILED
        logger.warning("stuck_expected_damaged_set_aside", kept_as=target.name)
        return _Aside.DONE
    finally:
        os.close(handle)
