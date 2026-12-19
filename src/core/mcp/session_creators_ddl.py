
from __future__ import annotations

import sqlite3
from typing import Tuple

from src.core.db import column_exists, table_exists

COLUMN = "created_title"
TABLES: Tuple[str, ...] = ("session_creators", "agent_spawn_links")

V114_COLUMNS: Tuple[Tuple[str, str, str], ...] = tuple((t, COLUMN, f"ALTER TABLE {t} ADD COLUMN {COLUMN} TEXT") for t in TABLES)

REVERSAL_SQL_V114: Tuple[str, ...] = ()


def apply_v114(conn: sqlite3.Connection) -> None:
    for table, column, statement in V114_COLUMNS:
        if table_exists(conn, table) and not column_exists(conn, table, column):
            conn.execute(statement)
