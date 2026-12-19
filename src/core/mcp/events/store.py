
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

import structlog

from src.core.mcp.events.catalog import (
    EVENT_AGENT_MESSAGE,
    canonical_arguments,
    matches_subscription,
)
from src.core.mcp.caller import TOKEN_ID_PREFIX

logger = structlog.get_logger(__name__)

DB_FILENAME = "mcp_events.db"

DEFAULT_TTL_MS = 24 * 60 * 60 * 1000
MIN_TTL_MS = 5 * 60 * 1000
MAX_TTL_MS = 7 * 24 * 60 * 60 * 1000
SECRET_ROTATION_WINDOW_S = 5 * 60

MAX_SUBSCRIPTIONS_PER_PRINCIPAL = 25
MAX_SUBSCRIPTIONS_TOTAL = 100

MAX_EVENT_LOG_ROWS = 500
EVENT_LOG_TTL_S = 24 * 60 * 60
MAX_DELIVERY_LEDGER_ROWS = 2000


class EventInputError(ValueError):
    pass


class SubscriptionLimitError(ValueError):
    pass


class DuplicateSubscriptionError(ValueError):

    def __init__(self, existing: "SubscriptionRecord") -> None:
        super().__init__(
            "this client already has a live subscription for this event; "
            "reuse it or unsubscribe it before subscribing a different callback url"
        )
        self.existing = existing


@dataclass(frozen=True)
class SubscriptionRecord:

    id: str
    principal_id: str
    principal_name: str
    event_name: str
    arguments: dict[str, Any]
    arguments_json: str
    callback_url: str
    secret: str
    previous_secret: Optional[str]
    previous_secret_until: Optional[float]
    created_at: float
    updated_at: float
    expires_at: float
    last_cursor: Optional[int]

    def active_previous_secret(self, now: float) -> Optional[str]:
        if (
            self.previous_secret
            and self.previous_secret_until is not None
            and now < self.previous_secret_until
        ):
            return self.previous_secret
        return None

    def refresh_before_iso(self) -> str:
        return format_iso_utc(self.expires_at)


@dataclass(frozen=True)
class StoredEvent:

    seq: int
    event_id: str
    event_name: str
    occurred_at: float
    target_principal: Optional[str]
    data: dict[str, Any]
    correlation_id: Optional[str] = None
    source_principal: Optional[str] = None

    def wire_payload(self) -> dict[str, Any]:
        return {
            "eventId": self.event_id,
            "name": self.event_name,
            "timestamp": format_iso_utc(self.occurred_at),
            "data": self.data,
            "cursor": str(self.seq),
        }


def format_iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def derive_subscription_id(
    principal_id: str, callback_url: str, event_name: str, arguments: Mapping[str, Any]
) -> str:
    canon = canonical_arguments(arguments)
    material = f"{principal_id}\x00{callback_url}\x00{event_name}\x00{canon}".encode("utf-8")
    return "sub_" + hashlib.sha256(material).hexdigest()[:24]


def compute_granted_ttl_ms(requested_ttl_ms: Any) -> int:
    if requested_ttl_ms is None:
        return DEFAULT_TTL_MS
    if isinstance(requested_ttl_ms, bool) or not isinstance(requested_ttl_ms, (int, float)):
        raise EventInputError("ttlMs must be a positive number of milliseconds or null")
    if requested_ttl_ms <= 0:
        raise EventInputError("ttlMs must be positive")
    val = int(requested_ttl_ms)
    return max(MIN_TTL_MS, min(val, MAX_TTL_MS))


_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_event_subscriptions (
    id TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL,
    principal_name TEXT NOT NULL,
    event_name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    callback_url TEXT NOT NULL,
    secret TEXT NOT NULL,
    previous_secret TEXT,
    previous_secret_until REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    last_cursor INTEGER,
    retired_at REAL
);
CREATE INDEX IF NOT EXISTS idx_mcp_subs_principal ON mcp_event_subscriptions(principal_id);
CREATE INDEX IF NOT EXISTS idx_mcp_subs_event ON mcp_event_subscriptions(event_name);

CREATE TABLE IF NOT EXISTS mcp_event_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    event_name TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    target_principal TEXT,
    correlation_id TEXT,
    source_principal TEXT,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mcp_events_name_seq ON mcp_event_log(event_name, seq);

CREATE TABLE IF NOT EXISTS mcp_event_deliveries (
    subscription_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    correlation_id TEXT,
    status TEXT NOT NULL,
    http_status INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (subscription_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_mcp_deliveries_updated ON mcp_event_deliveries(updated_at);
"""


_ONE_PER_KEY_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_mcp_subs_one_per_key "
    "ON mcp_event_subscriptions(principal_id, event_name, arguments_json) WHERE retired_at IS NULL"
)


def _retire_duplicate_subscriptions(conn: sqlite3.Connection, now: float) -> list[str]:
    rows = conn.execute(
        """SELECT id, principal_id, event_name, arguments_json FROM mcp_event_subscriptions
           WHERE retired_at IS NULL
           ORDER BY principal_id, event_name, arguments_json,
                    (expires_at > ?) DESC, created_at DESC, updated_at DESC, id DESC""",
        (now,),
    ).fetchall()
    seen: set[tuple[str, str, str]] = set()
    retired: list[str] = []
    for row in rows:
        key = (row["principal_id"], row["event_name"], row["arguments_json"])
        if key in seen:
            retired.append(row["id"])
        else:
            seen.add(key)
    for sub_id in retired:
        conn.execute("UPDATE mcp_event_subscriptions SET retired_at = ? WHERE id = ?", (now, sub_id))
    return retired


def _retire_filtered_bridges(conn: sqlite3.Connection, now: float) -> list[str]:
    rows = conn.execute(
        """SELECT id FROM mcp_event_subscriptions
           WHERE retired_at IS NULL AND event_name = ? AND substr(principal_id, 1, ?) = ? AND arguments_json != ?""",
        (EVENT_AGENT_MESSAGE, len(TOKEN_ID_PREFIX), TOKEN_ID_PREFIX, canonical_arguments({})),
    ).fetchall()
    retired = [row["id"] for row in rows]
    for sub_id in retired:
        conn.execute("UPDATE mcp_event_subscriptions SET retired_at = ? WHERE id = ?", (now, sub_id))
    return retired


def _row_to_sub(row: sqlite3.Row) -> SubscriptionRecord:
    args = json.loads(row["arguments_json"])
    return SubscriptionRecord(
        id=row["id"],
        principal_id=row["principal_id"],
        principal_name=row["principal_name"],
        event_name=row["event_name"],
        arguments=args if isinstance(args, dict) else {},
        arguments_json=row["arguments_json"],
        callback_url=row["callback_url"],
        secret=row["secret"],
        previous_secret=row["previous_secret"],
        previous_secret_until=row["previous_secret_until"],
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        expires_at=float(row["expires_at"]),
        last_cursor=row["last_cursor"],
    )


def _row_to_event(row: sqlite3.Row) -> StoredEvent:
    data = json.loads(row["data_json"])
    keys = row.keys()
    return StoredEvent(
        seq=int(row["seq"]),
        event_id=row["event_id"],
        event_name=row["event_name"],
        occurred_at=float(row["occurred_at"]),
        target_principal=row["target_principal"],
        data=data if isinstance(data, dict) else {},
        correlation_id=row["correlation_id"] if "correlation_id" in keys else None,
        source_principal=row["source_principal"] if "source_principal" in keys else None,
    )


class SubscriptionStore:

    def __init__(self, directory: Path, clock=time.time) -> None:
        self._dir = Path(directory)
        self._path = self._dir / DB_FILENAME
        self._clock = clock
        self._lock = threading.Lock()
        self._init_db()

    @property
    def db_path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        self._dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _enforce_mode_0600(self) -> None:
        try:
            if self._path.exists() and not self._path.is_symlink():
                os.chmod(self._path, 0o600)
        except OSError as exc:
            logger.warning("mcp_events_db_chmod_failed", error=type(exc).__name__)

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            event_cols = {r["name"] for r in conn.execute("PRAGMA table_info(mcp_event_log)").fetchall()}
            if "correlation_id" not in event_cols:
                conn.execute("ALTER TABLE mcp_event_log ADD COLUMN correlation_id TEXT")
            if "source_principal" not in event_cols:
                conn.execute("ALTER TABLE mcp_event_log ADD COLUMN source_principal TEXT")
            deliv_cols = {r["name"] for r in conn.execute("PRAGMA table_info(mcp_event_deliveries)").fetchall()}
            if "correlation_id" not in deliv_cols:
                conn.execute("ALTER TABLE mcp_event_deliveries ADD COLUMN correlation_id TEXT")
            if "http_status" not in deliv_cols:
                conn.execute("ALTER TABLE mcp_event_deliveries ADD COLUMN http_status INTEGER")
            sub_cols = {r["name"] for r in conn.execute("PRAGMA table_info(mcp_event_subscriptions)").fetchall()}
            if "retired_at" not in sub_cols:
                conn.execute("ALTER TABLE mcp_event_subscriptions ADD COLUMN retired_at REAL")
            retired = _retire_duplicate_subscriptions(conn, self._clock())
            replaced = _retire_filtered_bridges(conn, self._clock())
            conn.execute(_ONE_PER_KEY_INDEX)
            conn.commit()
        if retired:
            logger.warning("mcp_event_subscriptions_retired_duplicates", subscription_ids=retired)
        if replaced:
            logger.warning("mcp_event_subscriptions_replaced_by_bridge", subscription_ids=replaced)
        self._enforce_mode_0600()

    def prune_expired(self, now: Optional[float] = None) -> int:
        ts = self._clock() if now is None else now
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute(
                "DELETE FROM mcp_event_subscriptions WHERE expires_at <= ? AND retired_at IS NULL", (ts,)
            )
            removed = cur.rowcount
            cutoff = ts - EVENT_LOG_TTL_S
            conn.execute("DELETE FROM mcp_event_log WHERE occurred_at < ?", (cutoff,))
            conn.execute(
                """DELETE FROM mcp_event_log WHERE seq NOT IN (
                       SELECT seq FROM mcp_event_log ORDER BY seq DESC LIMIT ?
                   )""",
                (MAX_EVENT_LOG_ROWS,),
            )
            conn.execute(
                """DELETE FROM mcp_event_deliveries WHERE rowid NOT IN (
                       SELECT rowid FROM mcp_event_deliveries ORDER BY updated_at DESC LIMIT ?
                   )""",
                (MAX_DELIVERY_LEDGER_ROWS,),
            )
            conn.commit()
        return removed

    def head_cursor(self) -> Optional[str]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT MAX(seq) AS mx FROM mcp_event_log").fetchone()
            return str(row["mx"]) if row and row["mx"] is not None else None

    def upsert_subscription(
        self,
        *,
        principal_id: str,
        principal_name: str,
        event_name: str,
        arguments: Mapping[str, Any],
        callback_url: str,
        secret: str,
        ttl_ms: int,
        now: Optional[float] = None,
    ) -> SubscriptionRecord:
        ts = self._clock() if now is None else now
        canon = canonical_arguments(arguments)
        sub_id = derive_subscription_id(principal_id, callback_url, event_name, arguments)
        expires_at = ts + (ttl_ms / 1000.0)

        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                "DELETE FROM mcp_event_subscriptions WHERE expires_at <= ? AND retired_at IS NULL", (ts,)
            )
            existing = conn.execute(
                "SELECT * FROM mcp_event_subscriptions WHERE id = ? AND retired_at IS NULL", (sub_id,)
            ).fetchone()
            if existing is None:
                holder = _live_for_key(conn, principal_id, event_name, canon)
                if holder is not None:
                    raise DuplicateSubscriptionError(_row_to_sub(holder))
                mine = conn.execute(
                    "SELECT COUNT(*) AS c FROM mcp_event_subscriptions WHERE principal_id = ? AND retired_at IS NULL",
                    (principal_id,),
                ).fetchone()["c"]
                if mine >= MAX_SUBSCRIPTIONS_PER_PRINCIPAL:
                    raise SubscriptionLimitError(
                        f"at most {MAX_SUBSCRIPTIONS_PER_PRINCIPAL} active subscriptions per client"
                    )
                total = conn.execute(
                    "SELECT COUNT(*) AS c FROM mcp_event_subscriptions WHERE retired_at IS NULL"
                ).fetchone()["c"]
                if total >= MAX_SUBSCRIPTIONS_TOTAL:
                    raise SubscriptionLimitError(
                        f"at most {MAX_SUBSCRIPTIONS_TOTAL} active subscriptions on this computer"
                    )
                conn.execute(
                    """INSERT INTO mcp_event_subscriptions
                       (id, principal_id, principal_name, event_name, arguments_json, callback_url,
                        secret, previous_secret, previous_secret_until, created_at, updated_at, expires_at, last_cursor)
                       VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, NULL)""",
                    (sub_id, principal_id, principal_name, event_name, canon, callback_url, secret, ts, ts, expires_at),
                )
            else:
                prev_secret = existing["previous_secret"]
                prev_until = existing["previous_secret_until"]
                if existing["secret"] != secret:
                    prev_secret = existing["secret"]
                    prev_until = ts + SECRET_ROTATION_WINDOW_S
                conn.execute(
                    """UPDATE mcp_event_subscriptions
                       SET principal_name = ?, secret = ?, previous_secret = ?, previous_secret_until = ?,
                           updated_at = ?, expires_at = ?
                       WHERE id = ?""",
                    (principal_name, secret, prev_secret, prev_until, ts, expires_at, sub_id),
                )
            row = conn.execute("SELECT * FROM mcp_event_subscriptions WHERE id = ?", (sub_id,)).fetchone()
            conn.commit()
        self._enforce_mode_0600()
        return _row_to_sub(row)

    def get(self, subscription_id: str) -> Optional[SubscriptionRecord]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM mcp_event_subscriptions WHERE id = ? AND retired_at IS NULL", (subscription_id,)
            ).fetchone()
            return _row_to_sub(row) if row else None

    def live_for_key(
        self, principal_id: str, event_name: str, arguments: Mapping[str, Any], now: Optional[float] = None
    ) -> Optional[SubscriptionRecord]:
        ts = self._clock() if now is None else now
        with self._lock, closing(self._connect()) as conn:
            row = _live_for_key(conn, principal_id, event_name, canonical_arguments(arguments), ts)
            return _row_to_sub(row) if row else None

    def list_retired(self) -> list[SubscriptionRecord]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM mcp_event_subscriptions WHERE retired_at IS NOT NULL ORDER BY created_at ASC"
            ).fetchall()
            return [_row_to_sub(r) for r in rows]

    def list_active(
        self, *, principal_id: Optional[str] = None, event_name: Optional[str] = None, now: Optional[float] = None
    ) -> list[SubscriptionRecord]:
        ts = self._clock() if now is None else now
        clauses = ["expires_at > ?", "retired_at IS NULL"]
        params: list[Any] = [ts]
        if principal_id is not None:
            clauses.append("principal_id = ?")
            params.append(principal_id)
        if event_name is not None:
            clauses.append("event_name = ?")
            params.append(event_name)
        sql = f"SELECT * FROM mcp_event_subscriptions WHERE {' AND '.join(clauses)} ORDER BY created_at ASC"
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
            return [_row_to_sub(r) for r in rows]

    def delete_owned(self, subscription_id: str, principal_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute(
                "DELETE FROM mcp_event_subscriptions WHERE id = ? AND principal_id = ?",
                (subscription_id, principal_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def delete_by_id(self, subscription_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM mcp_event_subscriptions WHERE id = ?", (subscription_id,))
            conn.commit()
            return cur.rowcount > 0

    def delete_for_principal(self, principal_id: str) -> int:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute(
                "DELETE FROM mcp_event_subscriptions WHERE principal_id = ?", (principal_id,)
            )
            conn.commit()
            return cur.rowcount

    def record_event(
        self,
        *,
        event_name: str,
        data: Mapping[str, Any],
        target_principal: Optional[str] = None,
        event_id: Optional[str] = None,
        occurred_at: Optional[float] = None,
        correlation_id: Optional[str] = None,
        source_principal: Optional[str] = None,
    ) -> StoredEvent:
        ts = self._clock() if occurred_at is None else occurred_at
        eid = event_id or f"evt_{secrets.token_hex(12)}"
        data_json = json.dumps(dict(data), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        with self._lock, closing(self._connect()) as conn:
            existing = conn.execute(
                "SELECT * FROM mcp_event_log WHERE event_id = ?", (eid,)
            ).fetchone()
            if existing is not None:
                return _row_to_event(existing)
            cur = conn.execute(
                """INSERT INTO mcp_event_log
                   (event_id, event_name, occurred_at, target_principal, correlation_id, source_principal, data_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (eid, event_name, ts, target_principal, correlation_id, source_principal, data_json),
            )
            seq = int(cur.lastrowid)
            conn.execute(
                """DELETE FROM mcp_event_log WHERE seq NOT IN (
                       SELECT seq FROM mcp_event_log ORDER BY seq DESC LIMIT ?
                   )""",
                (MAX_EVENT_LOG_ROWS,),
            )
            row = conn.execute("SELECT * FROM mcp_event_log WHERE seq = ?", (seq,)).fetchone()
            conn.commit()
            return _row_to_event(row)

    def replay_since(
        self, sub: SubscriptionRecord, cursor: Optional[str]
    ) -> tuple[list[StoredEvent], bool, Optional[str]]:
        with self._lock, closing(self._connect()) as conn:
            bounds = conn.execute("SELECT MIN(seq) AS mn, MAX(seq) AS mx FROM mcp_event_log").fetchone()
            min_seq = bounds["mn"]
            max_seq = bounds["mx"]
            head = str(max_seq) if max_seq is not None else None
            if cursor is None:
                return [], False, head
            if not isinstance(cursor, str) or not cursor.isdigit():
                raise EventInputError("cursor must be a decimal sequence string or null")
            after_seq = int(cursor)
            truncated = min_seq is not None and after_seq < (min_seq - 1)
            rows = conn.execute(
                "SELECT * FROM mcp_event_log WHERE event_name = ? AND seq > ? ORDER BY seq ASC",
                (sub.event_name, after_seq),
            ).fetchall()

        matched: list[StoredEvent] = []
        for row in rows:
            evt = _row_to_event(row)
            if matches_subscription(
                event_name=evt.event_name,
                data=evt.data,
                target_principal=evt.target_principal,
                sub_principal=sub.principal_id,
                sub_event_name=sub.event_name,
                sub_filters=sub.arguments,
            ):
                matched.append(evt)
        return matched, truncated, head

    def is_delivered(self, subscription_id: str, event_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT status FROM mcp_event_deliveries WHERE subscription_id = ? AND event_id = ?",
                (subscription_id, event_id),
            ).fetchone()
            return bool(row and row["status"] in ("remote_accepted", "delivered"))

    def mark_delivery(
        self,
        subscription_id: str,
        event_id: str,
        status: str,
        attempts: int,
        *,
        seq: Optional[int] = None,
        correlation_id: Optional[str] = None,
        http_status: Optional[int] = None,
    ) -> None:
        ts = self._clock()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """INSERT INTO mcp_event_deliveries
                   (subscription_id, event_id, correlation_id, status, http_status, attempts, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(subscription_id, event_id) DO UPDATE SET
                     correlation_id = COALESCE(excluded.correlation_id, mcp_event_deliveries.correlation_id),
                     status = excluded.status,
                     http_status = excluded.http_status,
                     attempts = excluded.attempts,
                     updated_at = excluded.updated_at""",
                (subscription_id, event_id, correlation_id, status, http_status, attempts, ts),
            )
            if status in ("remote_accepted", "delivered") and seq is not None:
                conn.execute(
                    """UPDATE mcp_event_subscriptions
                       SET last_cursor = CASE WHEN last_cursor IS NULL OR last_cursor < ? THEN ? ELSE last_cursor END
                       WHERE id = ?""",
                    (seq, seq, subscription_id),
                )
            conn.commit()

    def get_delivery(self, subscription_id: str, event_id: str) -> Optional[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                """SELECT subscription_id, event_id, correlation_id, status, http_status, attempts, updated_at
                   FROM mcp_event_deliveries WHERE subscription_id = ? AND event_id = ?""",
                (subscription_id, event_id),
            ).fetchone()
            return dict(row) if row is not None else None


def _live_for_key(
    conn: sqlite3.Connection, principal_id: str, event_name: str, canon: str, now: Optional[float] = None
) -> Optional[sqlite3.Row]:
    sql = (
        "SELECT * FROM mcp_event_subscriptions WHERE principal_id = ? AND event_name = ? "
        "AND arguments_json = ? AND retired_at IS NULL"
    )
    params: list[Any] = [principal_id, event_name, canon]
    if now is not None:
        sql += " AND expires_at > ?"
        params.append(now)
    return conn.execute(sql, params).fetchone()


_stores: dict[str, SubscriptionStore] = {}
_stores_lock = threading.Lock()


def get_store(directory: Optional[Path] = None) -> SubscriptionStore:
    if directory is None:
        from src.config import settings

        directory = Path(settings.get_state_dir())
    key = str(Path(directory))
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = SubscriptionStore(Path(directory))
        return store
