
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Union

from src.core.safe_io.readonly_db import READONLY_TIMEOUT_DEFAULT_S, connect_readonly
from src.core.screens.skeleton import clean_skeleton, skeleton_hash

DB_NAME = "new_screens.db"
MAX_ENTRIES = 200
RETENTION_DAYS = 30

_SCHEMA = """
CREATE TABLE IF NOT EXISTS new_screens (
  hash TEXT PRIMARY KEY, skeleton TEXT NOT NULL, trigger TEXT NOT NULL, family TEXT NOT NULL,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, seen INTEGER NOT NULL
);
"""


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class NewScreenStore:

    def __init__(self, path: Union[Path, Callable[[], Path]]) -> None:
        self._path_of = path if callable(path) else (lambda: Path(path))
        self._lock = threading.Lock()

    def record(self, digest: str, skeleton: str, trigger: str, family: str, at: datetime) -> bool:
        stamp = _iso(at)
        cutoff = _iso(at - timedelta(days=RETENTION_DAYS))
        with self._lock, closing(sqlite3.connect(Path(self._path_of()), timeout=10.0)) as conn:
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(_SCHEMA)
            with conn:
                held = conn.execute("SELECT 1 FROM new_screens WHERE hash = ?", (digest,)).fetchone()
                if held is not None:
                    conn.execute("UPDATE new_screens SET last_seen = ?, seen = seen + 1 WHERE hash = ?", (stamp, digest))
                else:
                    conn.execute("INSERT INTO new_screens (hash, skeleton, trigger, family, first_seen, last_seen, seen) "
                                 "VALUES (?,?,?,?,?,?,1)", (digest, skeleton, trigger, family, stamp, stamp))
                conn.execute("DELETE FROM new_screens WHERE last_seen < ?", (cutoff,))
                conn.execute("DELETE FROM new_screens WHERE hash NOT IN "
                             "(SELECT hash FROM new_screens ORDER BY last_seen DESC, first_seen DESC LIMIT ?)", (MAX_ENTRIES,))
        return held is None


    def scrub(self) -> int:
        if not Path(self._path_of()).exists():
            return 0
        with self._lock, closing(sqlite3.connect(Path(self._path_of()), timeout=10.0)) as conn:
            conn.executescript(_SCHEMA)
            rows = conn.execute("SELECT hash, skeleton, trigger, family, first_seen, last_seen, seen FROM new_screens").fetchall()
            changed = 0
            with conn:
                for digest, skeleton, trigger, family, first, last, seen in rows:
                    cleaned = clean_skeleton(skeleton)
                    if cleaned == skeleton:
                        continue
                    changed += 1
                    conn.execute("DELETE FROM new_screens WHERE hash = ?", (digest,))
                    if not cleaned:
                        continue
                    conn.execute(
                        "INSERT INTO new_screens (hash, skeleton, trigger, family, first_seen, last_seen, seen) VALUES (?,?,?,?,?,?,?) "
                        "ON CONFLICT(hash) DO UPDATE SET seen = seen + excluded.seen, first_seen = min(first_seen, excluded.first_seen), "
                        "last_seen = max(last_seen, excluded.last_seen)", (skeleton_hash(cleaned), cleaned, trigger, family, first, last, seen))
        return changed


def list_screens(path: Path, limit: int = MAX_ENTRIES) -> List[Dict[str, Any]]:
    if not Path(path).exists():
        return []
    try:
        with closing(connect_readonly(path, timeout=READONLY_TIMEOUT_DEFAULT_S)) as conn:
            rows = conn.execute("SELECT hash, skeleton, trigger, family, first_seen, last_seen, seen FROM new_screens "
                                "ORDER BY last_seen DESC, first_seen DESC LIMIT ?", (max(1, limit),)).fetchall()
    except sqlite3.Error:
        return []
    keys = ("hash", "skeleton", "trigger", "family", "first_seen", "last_seen", "seen")
    shown: List[Dict[str, Any]] = []
    for row in rows:
        entry = dict(zip(keys, row))
        entry["skeleton"] = clean_skeleton(entry["skeleton"])
        if entry["skeleton"]:
            shown.append(entry)
    return shown
