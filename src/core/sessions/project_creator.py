
import sqlite3
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class ProjectCreator:

    session_uuid: str | None = None
    project_id: int | None = None
    peer_project_uid: str | None = None


project_creator: ContextVar[ProjectCreator | None] = ContextVar("project_creator", default=None)


def caller_project(conn: sqlite3.Connection, creator: ProjectCreator) -> tuple[int, int | None, str] | None:
    if creator.project_id is not None:
        where, value = "p.id = ?", creator.project_id
    elif creator.peer_project_uid:
        where, value = "p.uid = ?", creator.peer_project_uid
    elif creator.session_uuid:
        where, value = (
            "p.id = (SELECT project_id FROM sessions WHERE session_uuid = ? AND host_key = 'local')",
            creator.session_uuid,
        )
    else:
        return None
    row = conn.execute(
        "SELECT p.id, p.company_id, p.uid FROM projects p "
        f"WHERE {where} AND p.host_key = 'local' AND p.archived_at IS NULL",
        (value,),
    ).fetchone()
    return (row[0], row[1], row[2]) if row is not None else None
