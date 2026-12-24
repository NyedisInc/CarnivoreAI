
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from src.core.db_reuse.executor import Executor

import structlog

from src.core.companion_shell.rows import exclude_clause
from src.core.db import column_exists, table_exists
from src.core.lineage.row import NOT_LINEAGE_SQL
from src.core.hosts.ddl import LOCAL_HOST_KEY, host_scope
from src.core.sessions import errors as session_errors
from src.core.sessions.session_rows import select_sessions
from src.core.db_models import (
    DEFAULT_TMUX_SOCKET,
    SESSION_ATTRIBUTION_UNKNOWN,
    SESSION_LIFECYCLE_UNKNOWN,
    SESSION_ORIGIN_OBSERVED,
    SESSION_OWNED_ORIGINS,
)
from src.core.session_kind import UNLISTED_KINDS as SESSION_UNLISTED_KINDS

logger = structlog.get_logger()

SESSIONS_TABLE = "sessions"
PROJECTS_TABLE = "projects"


class SessionInstanceMismatchError(LookupError):
    pass


class SessionNotFoundError(session_errors.SessionNotFound):
    pass

def sessions_table_ready(conn: sqlite3.Connection) -> bool:
    return table_exists(conn, SESSIONS_TABLE)


def _project_join_ready(conn: sqlite3.Connection) -> bool:
    return table_exists(conn, PROJECTS_TABLE) and column_exists(
        conn, SESSIONS_TABLE, "project_id"
    )


def get_instance(
    conn: sqlite3.Connection,
    *,
    socket: str,
    name: str,
    epoch: Optional[int],
    host_key: str = LOCAL_HOST_KEY,
) -> Optional[Dict[str, Any]]:
    if not sessions_table_ready(conn):
        return None
    if epoch is None:
        return None
    scope_sql, scope_params = host_scope(conn, host_key)
    row = conn.execute(
        "SELECT * FROM sessions WHERE tmux_socket = ? AND tmux_name = ? "
        f"AND tmux_created_epoch = ?{scope_sql}",
        (socket, name, int(epoch), *scope_params),
    ).fetchone()
    return dict(row) if row is not None else None


def owned_instances(
    conn: sqlite3.Connection, *, socket: str = DEFAULT_TMUX_SOCKET,
    host_key: str = LOCAL_HOST_KEY,
) -> Set[Tuple[str, int]]:
    if not sessions_table_ready(conn):
        return set()
    placeholders = ", ".join("?" for _ in SESSION_OWNED_ORIGINS)
    scope_sql, scope_params = host_scope(conn, host_key)
    rows = conn.execute(
        "SELECT tmux_name, tmux_created_epoch FROM sessions "
        f"WHERE tmux_socket = ?{scope_sql} AND origin IN ({placeholders}) "
        "AND tmux_name IS NOT NULL AND tmux_created_epoch IS NOT NULL",
        (socket, *scope_params, *SESSION_OWNED_ORIGINS),
    ).fetchall()
    return {(str(row[0]), int(row[1])) for row in rows}


def owned_names(
    conn: sqlite3.Connection, *, socket: str = DEFAULT_TMUX_SOCKET
) -> Set[str]:
    return {name for name, _epoch in owned_instances(conn, socket=socket)}


def list_sessions(
    conn: sqlite3.Connection,
    *,
    lifecycle: Optional[str] = None,
    include_archived: bool = True,
    include_lineage: bool = False,
    include_automated: bool = True,
    include_companions: bool = False,
    columns: Optional[Iterable[str]] = None,
    lifecycle_sources: Optional[Sequence[str]] = None,
    excluded_lifecycle_sources: Sequence[str] = (),
) -> List[Dict[str, Any]]:
    if not sessions_table_ready(conn):
        return []
    clauses: List[str] = []
    values: List[Any] = []
    if lifecycle is not None:
        clauses.append("s.lifecycle = ?")
        values.append(lifecycle)
    if not include_archived:
        clauses.append("s.archived_at IS NULL")
    if not include_lineage:
        clauses.append(NOT_LINEAGE_SQL)
    if not include_automated and column_exists(conn, "sessions", "kind"):
        clauses.append(f"COALESCE(s.kind, '') NOT IN ({','.join('?' for _ in SESSION_UNLISTED_KINDS)})")
        values.extend(SESSION_UNLISTED_KINDS)
    if not include_companions:
        companion = exclude_clause(conn, "s")
        if companion:
            clauses.append(companion[len(" AND "):])
    if lifecycle_sources is not None:
        clauses.append(f"s.lifecycle_source IN ({','.join('?' for _ in lifecycle_sources)})")
        values.extend(lifecycle_sources)
    if excluded_lifecycle_sources:
        marks = ",".join("?" for _ in excluded_lifecycle_sources)
        clauses.append(f"(s.lifecycle_source IS NULL OR s.lifecycle_source NOT IN ({marks}))")
        values.extend(excluded_lifecycle_sources)
    return select_sessions(conn, columns, clauses, values, project_join=_project_join_ready(conn))


def listable_sessions(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    return list_sessions(
        conn, include_archived=False, include_automated=False
    )


def archive_session(
    conn: sqlite3.Connection,
    session_uuid: str,
    *,
    now: Optional[str] = None,
) -> bool:
    from src.core.trail_entry import utc_now

    if not sessions_table_ready(conn):
        raise SessionNotFoundError(session_uuid)
    row = conn.execute(
        "SELECT archived_at FROM sessions WHERE session_uuid = ?",
        (session_uuid,),
    ).fetchone()
    if row is None:
        raise SessionNotFoundError(session_uuid)
    if row["archived_at"] is not None:
        return False

    stamp = now or utc_now()
    conn.execute(
        "UPDATE sessions SET archived_at = ?, updated_at = ? "
        "WHERE session_uuid = ? AND archived_at IS NULL",
        (stamp, stamp, session_uuid),
    )
    conn.commit()
    logger.info(
        "session_archived", session_uuid=session_uuid, archived_at=stamp
    )
    _publish_listing_changed(session_uuid)
    return True


def _publish_listing_changed(session_uuid: str) -> None:
    from src.plugins.sdk import session_listing_events

    session_listing_events.publish_changed(session_uuid)


def unarchive_session(
    conn: sqlite3.Connection,
    session_uuid: str,
    *,
    now: Optional[str] = None,
) -> bool:
    from src.core.trail_entry import utc_now

    if not sessions_table_ready(conn):
        raise SessionNotFoundError(session_uuid)
    row = conn.execute(
        "SELECT archived_at FROM sessions WHERE session_uuid = ?",
        (session_uuid,),
    ).fetchone()
    if row is None:
        raise SessionNotFoundError(session_uuid)
    if row["archived_at"] is None:
        return False

    stamp = now or utc_now()
    conn.execute(
        "UPDATE sessions SET archived_at = NULL, updated_at = ? "
        "WHERE session_uuid = ? AND archived_at IS NOT NULL",
        (stamp, session_uuid),
    )
    conn.commit()
    logger.info("session_unarchived", session_uuid=session_uuid)
    _publish_listing_changed(session_uuid)
    return True


def notification_policy_rows(
    conn: sqlite3.Connection, *, socket: str = DEFAULT_TMUX_SOCKET
) -> List[Dict[str, Any]]:
    if not sessions_table_ready(conn):
        return []
    if not column_exists(conn, SESSIONS_TABLE, "notifications_muted"):
        return []
    if not column_exists(
        conn, SESSIONS_TABLE, "notification_policy_generation"
    ):
        return []
    has_agent_managed = column_exists(conn, SESSIONS_TABLE, "agent_managed")
    select_cols = (
        "SELECT session_uuid, tmux_socket, tmux_name, tmux_created_epoch, "
        "notifications_muted, notification_policy_generation"
        + (", agent_managed " if has_agent_managed else " ")
        + "FROM sessions ORDER BY tmux_created_epoch ASC, id ASC"
    )
    rows = conn.execute(select_cols).fetchall()
    out: List[Dict[str, Any]] = []
    for raw in rows:
        row = dict(raw)
        epoch = row.get("tmux_created_epoch")
        try:
            epoch_value = int(epoch) if epoch is not None else None
        except (TypeError, ValueError):
            epoch_value = None
        out.append(
            {
                "session_uuid": row.get("session_uuid"),
                "tmux_socket": row.get("tmux_socket") or socket,
                "tmux_name": row.get("tmux_name"),
                "tmux_created_epoch": epoch_value,
                "muted": bool(row.get("notifications_muted")),
                "agent_managed": bool(row.get("agent_managed")) if has_agent_managed else False,
                "generation": int(
                    row.get("notification_policy_generation") or 0
                ),
            }
        )
    return out


def get_notification_policy(
    conn: sqlite3.Connection, session_uuid: str
) -> Dict[str, Any]:
    if not sessions_table_ready(conn):
        raise SessionNotFoundError(session_uuid)
    if not column_exists(conn, SESSIONS_TABLE, "notifications_muted"):
        raise SessionNotFoundError(session_uuid)
    has_agent_managed = column_exists(conn, SESSIONS_TABLE, "agent_managed")
    row = conn.execute(
        "SELECT notifications_muted, notification_policy_generation"
        + (", agent_managed " if has_agent_managed else " ")
        + "FROM sessions WHERE session_uuid = ?",
        (session_uuid,),
    ).fetchone()
    if row is None:
        raise SessionNotFoundError(session_uuid)
    return {
        "muted": bool(row["notifications_muted"]),
        "agent_managed": bool(row["agent_managed"]) if has_agent_managed else False,
        "generation": int(row["notification_policy_generation"] or 0),
    }


def set_notification_mute(
    conn: sqlite3.Connection,
    session_uuid: str,
    *,
    muted: bool,
    agent_managed: Optional[bool] = None,
    expected_tmux_name: Optional[str] = None,
    expected_tmux_created_epoch: Optional[int] = None,
    now: Optional[str] = None,
) -> Dict[str, Any]:
    from src.core.trail_entry import utc_now

    if not sessions_table_ready(conn):
        raise SessionNotFoundError(session_uuid)
    if not column_exists(conn, SESSIONS_TABLE, "notifications_muted"):
        raise SessionNotFoundError(session_uuid)
    has_agent_managed = column_exists(conn, SESSIONS_TABLE, "agent_managed")
    row = conn.execute(
        "SELECT tmux_name, tmux_created_epoch, notifications_muted, "
        "notification_policy_generation"
        + (", agent_managed " if has_agent_managed else " ")
        + "FROM sessions WHERE session_uuid = ?",
        (session_uuid,),
    ).fetchone()
    if row is None:
        raise SessionNotFoundError(session_uuid)

    if expected_tmux_name is not None and expected_tmux_created_epoch is not None:
        stored_epoch = row["tmux_created_epoch"]
        try:
            stored_epoch = (
                int(stored_epoch) if stored_epoch is not None else None
            )
        except (TypeError, ValueError):
            stored_epoch = None
        if (
            row["tmux_name"] != expected_tmux_name
            or stored_epoch != int(expected_tmux_created_epoch)
        ):
            logger.warning(
                "session_notification_mute_instance_mismatch",
                session_uuid=session_uuid,
                expected_tmux_name=expected_tmux_name,
                expected_epoch=int(expected_tmux_created_epoch),
                stored_tmux_name=row["tmux_name"],
                stored_epoch=stored_epoch,
            )
            raise SessionInstanceMismatchError(session_uuid)

    current_muted = bool(row["notifications_muted"])
    current_agent_managed = bool(row["agent_managed"]) if has_agent_managed else False
    current_generation = int(row["notification_policy_generation"] or 0)
    wanted = bool(muted)
    if agent_managed is not None:
        wanted_agent_managed = bool(agent_managed) if has_agent_managed else False
    elif not wanted and current_agent_managed:
        wanted_agent_managed = False
    else:
        wanted_agent_managed = current_agent_managed
    stored_name = row["tmux_name"]
    try:
        stored_epoch_out = (
            int(row["tmux_created_epoch"])
            if row["tmux_created_epoch"] is not None
            else None
        )
    except (TypeError, ValueError):
        stored_epoch_out = None

    if current_muted == wanted and current_agent_managed == wanted_agent_managed:
        return {
            "muted": current_muted,
            "agent_managed": current_agent_managed,
            "generation": current_generation,
            "changed": False,
            "tmux_name": stored_name,
            "tmux_created_epoch": stored_epoch_out,
        }

    next_generation = current_generation + 1
    stamp = now or utc_now()
    if has_agent_managed:
        conn.execute(
            "UPDATE sessions SET notifications_muted = ?, agent_managed = ?, "
            "notification_policy_generation = ?, updated_at = ? "
            "WHERE session_uuid = ?",
            (1 if wanted else 0, 1 if wanted_agent_managed else 0, next_generation, stamp, session_uuid),
        )
    else:
        conn.execute(
            "UPDATE sessions SET notifications_muted = ?, "
            "notification_policy_generation = ?, updated_at = ? "
            "WHERE session_uuid = ?",
            (1 if wanted else 0, next_generation, stamp, session_uuid),
        )
    conn.commit()
    logger.info(
        "session_notification_mute_set",
        session_uuid=session_uuid,
        muted=wanted,
        agent_managed=wanted_agent_managed,
        policy_generation=next_generation,
    )
    return {
        "muted": wanted,
        "agent_managed": wanted_agent_managed,
        "generation": next_generation,
        "changed": True,
        "tmux_name": stored_name,
        "tmux_created_epoch": stored_epoch_out,
    }


def needs_attention(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    if not sessions_table_ready(conn):
        return []
    rows = conn.execute(
        "SELECT * FROM sessions "
        "WHERE (lifecycle = ? OR project_attribution = ?) "
        "AND parent_session_id IS NULL "
        "AND archived_at IS NULL"
        + exclude_clause(conn)
        + " ORDER BY id DESC",
        (SESSION_LIFECYCLE_UNKNOWN, SESSION_ATTRIBUTION_UNKNOWN),
    ).fetchall()
    return [dict(row) for row in rows]


def uuid_for_row(conn: sqlite3.Connection, row_id: Optional[int]) -> Optional[str]:
    if row_id is None:
        return None
    row = conn.execute("SELECT session_uuid FROM sessions WHERE id = ?", (int(row_id),)).fetchone()
    return str(row[0]) if row is not None and row[0] else None


def count_sessions(conn: sqlite3.Connection) -> int:
    if not sessions_table_ready(conn):
        return 0
    row = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
    return int(row[0]) if row else 0


def is_owned_origin(origin: Optional[str]) -> bool:
    return origin in SESSION_OWNED_ORIGINS


def observed_origin_for(name: str, owned_tmux_names: Set[str]) -> str:
    from src.core.db_models import SESSION_ORIGIN_CREATED

    return (
        SESSION_ORIGIN_CREATED
        if name in owned_tmux_names
        else SESSION_ORIGIN_OBSERVED
    )


def identity_for_instance(
    conn: sqlite3.Connection,
    *,
    socket: str,
    name: str,
    epoch: Optional[int],
    host_key: str = LOCAL_HOST_KEY,
) -> Optional[Dict[str, Any]]:
    if not sessions_table_ready(conn) or not name or epoch is None:
        return None
    scope_sql, scope_params = host_scope(conn, host_key)
    row = conn.execute(
        "SELECT id, parent_session_id, fork_kind, agent_type, agent_family, "
        "agent_family_source FROM sessions "
        f"WHERE tmux_socket = ?{scope_sql} AND tmux_name = ? AND tmux_created_epoch = ?",
        (socket, *scope_params, name, epoch),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "parent_session_id": row["parent_session_id"],
        "fork_kind": row["fork_kind"],
        "agent_type": row["agent_type"],
        "agent_family": row["agent_family"],
        "agent_family_source": row["agent_family_source"],
    }


def identity_for_live_name(
    conn: Executor, *, socket: str, name: str, host_key: str = LOCAL_HOST_KEY
) -> Optional[Dict[str, Any]]:
    if not sessions_table_ready(conn) or not name:
        return None
    project_ready = _project_join_ready(conn)
    if project_ready:
        scope_sql, scope_params = host_scope(conn, host_key, column="s.host_key")
        row = conn.execute(
            "SELECT s.id, s.parent_session_id, s.fork_kind, s.agent_type, s.agent_family, "
            "s.agent_family_source, s.claude_session_uuid, s.launch_record, s.project_id, s.session_uuid, "
            "p.display_name AS project_name "
            "FROM sessions s "
            "LEFT JOIN projects p ON p.id = s.project_id "
            f"WHERE s.tmux_socket = ?{scope_sql} AND s.tmux_name = ? "
            "AND s.tmux_created_epoch IS NOT NULL "
            "ORDER BY s.tmux_created_epoch DESC, s.id DESC LIMIT 1",
            (socket, *scope_params, name),
        ).fetchone()
    else:
        scope_sql, scope_params = host_scope(conn, host_key)
        row = conn.execute(
            "SELECT id, parent_session_id, fork_kind, agent_type, agent_family, "
            "agent_family_source, claude_session_uuid, launch_record, session_uuid "
            "FROM sessions "
            f"WHERE tmux_socket = ?{scope_sql} AND tmux_name = ? "
            "AND tmux_created_epoch IS NOT NULL "
            "ORDER BY tmux_created_epoch DESC, id DESC LIMIT 1",
            (socket, *scope_params, name),
        ).fetchone()
    if row is None:
        return None
    project_id = row["project_id"] if project_ready else None
    project_name = row["project_name"] if project_ready else None
    return {
        "id": int(row["id"]),
        "parent_session_id": row["parent_session_id"],
        "fork_kind": row["fork_kind"],
        "agent_type": row["agent_type"],
        "agent_family": row["agent_family"],
        "agent_family_source": row["agent_family_source"],
        "claude_session_uuid": row["claude_session_uuid"] or None,
        "launch_record": row["launch_record"],
        "session_uuid": row["session_uuid"] or None,
        "project_id": int(project_id) if project_id is not None else None,
        "project_name": project_name,
    }
