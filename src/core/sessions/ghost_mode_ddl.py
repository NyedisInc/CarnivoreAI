
from __future__ import annotations

import sqlite3
from typing import Tuple

from src.core.db import column_exists, table_exists

COLUMN = "agent_managed"
TABLE = "sessions"

V115_COLUMNS: Tuple[Tuple[str, str, str], ...] = (
    (TABLE, COLUMN, f"ALTER TABLE {TABLE} ADD COLUMN {COLUMN} INTEGER NOT NULL DEFAULT 0"),
)

REVERSAL_SQL_V115: Tuple[str, ...] = ()


def apply_v115(conn: sqlite3.Connection) -> None:
    for table, column, statement in V115_COLUMNS:
        if table_exists(conn, table) and not column_exists(conn, table, column):
            conn.execute(statement)
