
from __future__ import annotations

import json
import sqlite3
from typing import Any, List, Optional, Sequence


class FloatInRows(ValueError):
    pass


def _refuse_float(digits: str) -> float:
    raise FloatInRows(f"a float cannot be read back exactly from {digits}")


def fetch_rows(conn: sqlite3.Connection, query: str, values: Sequence[Any], columns: Sequence[str]) -> List[List[Any]]:
    listed = ", ".join('"' + name.replace('"', '""') + '"' for name in columns)
    try:
        packed = conn.execute(f"SELECT json_group_array(json_array({listed})) FROM ({query})", tuple(values)).fetchone()[0]
    except sqlite3.OperationalError as exc:
        if "json" not in str(exc).lower():
            raise
    else:
        try:
            return json.loads(packed, parse_float=_refuse_float)
        except ValueError:
            pass
    return [list(row) for row in conn.execute(query, tuple(values)).fetchall()]


def table_columns(conn: sqlite3.Connection, table: str, schema: Optional[str] = None) -> List[str]:
    return [row[0] for row in fetch_rows(conn, "SELECT name FROM pragma_table_info(?, ?) ORDER BY cid", (table, schema), ("name",))]
