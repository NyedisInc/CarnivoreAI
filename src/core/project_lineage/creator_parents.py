
import sqlite3

from src.core.db import set_meta

_PREFIX = "project_creator_parent:"


def record_creator_parent(conn: sqlite3.Connection, project_id: int, parent_uid: str) -> None:
    row = conn.execute("SELECT uid FROM projects WHERE id = ?", (project_id,)).fetchone()
    set_meta(conn, _PREFIX + row[0], parent_uid)


def read_creator_parents(conn: sqlite3.Connection) -> dict[str, str]:
    return dict(conn.execute(
        "SELECT p.uid, m.value FROM projects p JOIN meta m ON m.key = ? || p.uid",
        (_PREFIX,),
    ).fetchall())
