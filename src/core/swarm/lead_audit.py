
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, List, Optional

RETENTION_S = 90 * 24 * 3600
REFUSED = "refused"
WOULD_REFUSE = "would_refuse"

_SCHEMA = """CREATE TABLE IF NOT EXISTS refusals (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    tool_called TEXT NOT NULL,
    tool TEXT NOT NULL,
    session_id TEXT NOT NULL,
    session_row_id INTEGER,
    tmux_name TEXT NOT NULL,
    agent_id INTEGER,
    rank TEXT NOT NULL,
    project_id INTEGER,
    turn_authority TEXT NOT NULL,
    beast_armed INTEGER NOT NULL,
    beast_writes INTEGER NOT NULL,
    rule TEXT NOT NULL,
    outcome TEXT NOT NULL,
    target_ids TEXT,
    args_hash TEXT NOT NULL
)"""


@dataclass(frozen=True)
class Row:

    at: float
    tool_called: str
    tool: str
    session_id: str
    session_row_id: Optional[int]
    tmux_name: str
    agent_id: Optional[int]
    rank: str
    project_id: Optional[int]
    turn_authority: str
    beast_armed: bool
    beast_writes: bool
    rule: str
    outcome: str
    target_ids: Optional[str]
    args_hash: str


def args_hash(args: Any) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()


def db_path() -> Path:
    from src.config import settings

    return Path(settings.get_state_dir()) / "swarm_lockdown.db"


def _connect() -> sqlite3.Connection:
    path = db_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    conn = sqlite3.connect(path, timeout=5)
    conn.execute(_SCHEMA)
    return conn


def write(row: Row) -> None:
    data = asdict(row)
    data["beast_armed"], data["beast_writes"] = int(row.beast_armed), int(row.beast_writes)
    cols = ", ".join(data)
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM refusals WHERE at < ?", (row.at - RETENTION_S,))
        conn.execute(f"INSERT INTO refusals ({cols}) VALUES ({', '.join('?' for _ in data)})", tuple(data.values()))


def recent(limit: int = 100, *, agent_id: Optional[int] = None, rule: Optional[str] = None, since: Optional[float] = None) -> List[dict]:
    where, values = [], []
    for column, value in (("agent_id = ?", agent_id), ("rule = ?", rule), ("at >= ?", since)):
        if value is not None:
            where.append(column)
            values.append(value)
    clause = f"WHERE {' AND '.join(where)} " if where else ""
    with closing(_connect()) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(f"SELECT * FROM refusals {clause}ORDER BY id DESC LIMIT ?", (*values, int(limit)))]


def refused_since(session_row_id: int, since: float) -> int:
    with closing(_connect()) as conn:
        row = conn.execute("SELECT COUNT(*) FROM refusals WHERE session_row_id = ? AND at >= ? AND outcome = ? "
                           "AND tool NOT IN ('launch', 'paste') AND rule NOT IN ('typing_into_lead', 'shell_escape')",
                           (int(session_row_id), since, REFUSED)).fetchone()
    return int(row[0])


def typed_into(agent_id: int, *, since: float) -> bool:
    try:
        with closing(_connect()) as conn:
            row = conn.execute("SELECT 1 FROM refusals WHERE agent_id = ? AND at >= ? AND outcome = ? "
                               "AND rule IN ('typing_into_lead', 'shell_escape') LIMIT 1", (int(agent_id), since, WOULD_REFUSE)).fetchone()
    except (sqlite3.Error, OSError):
        return False
    return row is not None


def now() -> float:
    return time.time()
