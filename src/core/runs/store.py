
from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

KEEP_RUNS = 500
DB_NAME = "runs.db"

RUNNING, EXITED, STOPPED, GONE, FAILED = "running", "exited", "stopped", "gone", "failed"
OUTCOMES = (RUNNING, EXITED, STOPPED, GONE, FAILED)

_DDL = (
    "CREATE TABLE IF NOT EXISTS runs ("
    " id TEXT PRIMARY KEY, started_by TEXT NOT NULL, label TEXT, command TEXT NOT NULL, working_dir TEXT NOT NULL,"
    " computer TEXT NOT NULL, session_id TEXT, tmux_name TEXT, tmux_socket TEXT, started_at REAL NOT NULL,"
    " ended_at REAL, exit_code INTEGER, outcome TEXT NOT NULL, output_tail TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS ix_runs_started ON runs(started_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_runs_live ON runs(outcome) WHERE outcome = 'running'",
)


class RunStoreError(Exception):
    pass


class NotAnEndingOutcome(ValueError):
    pass


@dataclass
class RunRecord:

    id: str
    started_by: str
    label: Optional[str]
    command: str
    working_dir: str
    computer: str
    session_id: Optional[str]
    tmux_name: Optional[str]
    tmux_socket: Optional[str]
    started_at: float
    ended_at: Optional[float] = None
    exit_code: Optional[int] = None
    outcome: str = RUNNING
    output_tail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_COLUMNS = tuple(RunRecord.__dataclass_fields__)


class RunStore:

    def __init__(self, state_dir: Path) -> None:
        self.path = Path(state_dir) / DB_NAME

    def _connect(self) -> sqlite3.Connection:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=5.0)
            conn.row_factory = sqlite3.Row
            for statement in _DDL:
                conn.execute(statement)
            return conn
        except (sqlite3.Error, OSError) as exc:
            raise RunStoreError(f"open the run log: {type(exc).__name__}") from exc

    def record(self, run: RunRecord) -> None:
        values = tuple(getattr(run, c) for c in _COLUMNS)
        try:
            with closing(self._connect()) as conn:
                conn.execute(f"INSERT INTO runs ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})", values)
                conn.execute("DELETE FROM runs WHERE outcome != 'running' AND id NOT IN "
                             "(SELECT id FROM runs ORDER BY started_at DESC LIMIT ?)", (KEEP_RUNS,))
                conn.commit()
        except sqlite3.Error as exc:
            raise RunStoreError(f"record a run: {type(exc).__name__}") from exc

    def finish(self, run_id: str, *, outcome: str, exit_code: Optional[int], output_tail: str,
               ended_at: Optional[float] = None) -> Optional[RunRecord]:
        if outcome not in OUTCOMES or outcome == RUNNING:
            raise NotAnEndingOutcome(f"not an ending outcome: {outcome!r}")
        try:
            with closing(self._connect()) as conn:
                conn.execute("UPDATE runs SET outcome = ?, exit_code = ?, output_tail = ?, ended_at = ? "
                             "WHERE id = ? AND outcome = 'running'",
                             (outcome, exit_code, output_tail, ended_at or time.time(), run_id))
                conn.commit()
                row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        except sqlite3.Error as exc:
            raise RunStoreError(f"finish a run: {type(exc).__name__}") from exc
        return _record(row)

    def get(self, run_id: str) -> Optional[RunRecord]:
        try:
            with closing(self._connect()) as conn:
                return _record(conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone())
        except sqlite3.Error as exc:
            raise RunStoreError(f"read a run: {type(exc).__name__}") from exc

    def list(self, *, limit: int = 100, started_by: Optional[str] = None) -> List[RunRecord]:
        where, params = ("WHERE started_by = ?", [started_by]) if started_by else ("", [])
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute(f"SELECT * FROM runs {where} ORDER BY started_at DESC LIMIT ?",
                                    (*params, max(1, int(limit)))).fetchall()
        except sqlite3.Error as exc:
            raise RunStoreError(f"list runs: {type(exc).__name__}") from exc
        return [r for r in (_record(row) for row in rows) if r is not None]

    def running(self) -> List[RunRecord]:
        try:
            with closing(self._connect()) as conn:
                rows = conn.execute("SELECT * FROM runs WHERE outcome = 'running' ORDER BY started_at").fetchall()
        except sqlite3.Error as exc:
            raise RunStoreError(f"list running runs: {type(exc).__name__}") from exc
        return [r for r in (_record(row) for row in rows) if r is not None]


def _record(row: Optional[sqlite3.Row]) -> Optional[RunRecord]:
    return None if row is None else RunRecord(**{c: row[c] for c in _COLUMNS})
