
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Tuple, Union

from src.core.safe_io.readonly_db import READONLY_TIMEOUT_DEFAULT_S, connect_readonly

DB_NAME = "state_audit.db"
RETENTION_DAYS = 30
MAX_DAYS_READ = RETENTION_DAYS

Shape = Tuple[str, str, str, str]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS state_counts (
  day TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL, tier TEXT NOT NULL, family TEXT NOT NULL,
  count INTEGER NOT NULL, PRIMARY KEY (day, state, reason, tier, family)
);
"""


class StateAuditStore:

    def __init__(self, path: Union[Path, Callable[[], Path]]) -> None:
        self._path_of = path if callable(path) else (lambda: Path(path))
        self._lock = threading.Lock()

    def add_counts(self, day: str, counts: Mapping[Shape, int]) -> None:
        if not counts:
            return
        cutoff = (date.fromisoformat(day) - timedelta(days=RETENTION_DAYS)).isoformat()
        with self._lock, closing(sqlite3.connect(Path(self._path_of()), timeout=10.0)) as conn:
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(_SCHEMA)
            with conn:
                conn.executemany(
                    "INSERT INTO state_counts (day, state, reason, tier, family, count) VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT (day, state, reason, tier, family) DO UPDATE SET count = count + excluded.count",
                    [(day, *shape, int(n)) for shape, n in counts.items()],
                )
                conn.execute("DELETE FROM state_counts WHERE day < ?", (cutoff,))


def read_days(path: Path, days: int, today: date | None = None) -> List[Dict[str, object]]:
    if not Path(path).exists():
        return []
    first = ((today or datetime.now(timezone.utc).date()) - timedelta(days=max(1, days) - 1)).isoformat()
    try:
        with closing(connect_readonly(path, timeout=READONLY_TIMEOUT_DEFAULT_S)) as conn:
            rows = conn.execute(
                "SELECT day, state, reason, tier, family, count FROM state_counts WHERE day >= ? "
                "ORDER BY day DESC, count DESC", (first,)).fetchall()
    except sqlite3.Error:
        return []
    out: Dict[str, List[Dict[str, object]]] = {}
    for day, state, reason, tier, family, count in rows:
        out.setdefault(day, []).append(
            {"state": state, "reason": reason, "tier": tier, "family": family, "count": count})
    return [{"day": day, "rows": rows_} for day, rows_ in out.items()]
