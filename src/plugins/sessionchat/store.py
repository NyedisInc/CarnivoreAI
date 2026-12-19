
from __future__ import annotations

import time
from contextlib import closing
from typing import AbstractSet, Any, Callable, List, Optional, Sequence, Tuple

from src.plugins.sdk import CplugStorage
from src.plugins.sdk.session_chat import ROW_FIELDS, Row, states

class UnknownChatColumnError(ValueError):
    pass


MIGRATIONS = (
    """
    CREATE TABLE chat_rows (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT NOT NULL UNIQUE,
        session_uuid TEXT NOT NULL,
        body TEXT NOT NULL,
        state TEXT NOT NULL,
        reason TEXT,
        offer TEXT,
        stop_kind TEXT,
        conv TEXT,
        "after" INTEGER NOT NULL DEFAULT 0,
        after_serial TEXT,
        sent_at_pos INTEGER,
        ids TEXT NOT NULL DEFAULT '[]',
        queue_event TEXT,
        bound_event TEXT,
        bound_offset INTEGER,
        turn INTEGER,
        replaces TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE INDEX chat_rows_session ON chat_rows(session_uuid, seq);
    CREATE INDEX chat_rows_state ON chat_rows(state);
    """,
    """
    ALTER TABLE chat_rows ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE chat_rows ADD COLUMN post_mark INTEGER;
    """,
    "ALTER TABLE chat_rows ADD COLUMN pasted_at REAL;",
    """
    ALTER TABLE chat_rows ADD COLUMN client_id TEXT;
    CREATE UNIQUE INDEX chat_rows_client ON chat_rows(session_uuid, client_id) WHERE client_id IS NOT NULL;
    """,
)

OUTBOX_HELD: str = "held"
WRITABLE = frozenset(ROW_FIELDS) - {"id", "seq", "session_uuid", "created_at", "client_id"}
_COLUMNS = ", ".join(f'"{name}"' for name in ROW_FIELDS)


def _quoted(names: Sequence[str]) -> str:
    return ", ".join(f'"{name}"' for name in names)


def _state_of(status: str) -> str:
    return states.QUEUED if status == OUTBOX_HELD else status


class ChatStore:

    def __init__(self, storage: CplugStorage, clock: Callable[[], float] = time.time) -> None:
        self._storage, self._clock = storage, clock

    def _rows(self, sql: str, args: Sequence[Any] = ()) -> List[Row]:
        with closing(self._storage.connect(False)) as conn:
            return [dict(r) for r in conn.execute(sql, tuple(args)).fetchall()]

    def insert(self, row: Row) -> Row:
        now = self._clock()
        fields = {**row, "created_at": now, "updated_at": now}
        names = [n for n in ROW_FIELDS if n != "seq" and n in fields]
        with closing(self._storage.connect(True)) as conn:
            conn.execute(f"INSERT INTO chat_rows ({_quoted(names)}) VALUES ({', '.join('?' * len(names))})",
                         [fields[n] for n in names])
            conn.commit()
        stored = self.get(row["id"])
        assert stored is not None
        return stored

    def insert_once(self, row: Row) -> Tuple[Row, bool]:
        client_id = row.get("client_id")
        if client_id is None:
            return self.insert(row), True
        now = self._clock()
        fields = {**row, "created_at": now, "updated_at": now}
        names = [n for n in ROW_FIELDS if n != "seq" and n in fields]
        with closing(self._storage.connect(True)) as conn:
            made = conn.execute(f"INSERT INTO chat_rows ({_quoted(names)}) VALUES ({', '.join('?' * len(names))}) "
                                "ON CONFLICT (session_uuid, client_id) WHERE client_id IS NOT NULL DO NOTHING",
                                [fields[n] for n in names]).rowcount
            conn.commit()
        found = self._rows(f"SELECT {_COLUMNS} FROM chat_rows WHERE session_uuid = ? AND client_id = ?", (row["session_uuid"], client_id))
        assert found, "a conflict means the row exists"
        return found[0], made == 1

    def get(self, row_id: str) -> Optional[Row]:
        found = self._rows(f"SELECT {_COLUMNS} FROM chat_rows WHERE id = ?", (row_id,))
        return found[0] if found else None

    def update(self, row_id: str, **fields: Any) -> Optional[Row]:
        unknown = set(fields) - WRITABLE
        if unknown:
            raise UnknownChatColumnError(f"not a writable chat column: {sorted(unknown)}")
        if fields:
            sets = ", ".join(f'"{name}" = ?' for name in fields)
            with closing(self._storage.connect(True)) as conn:
                conn.execute(f'UPDATE chat_rows SET {sets}, updated_at = ? WHERE id = ?', [*fields.values(), self._clock(), row_id])
                conn.commit()
        return self.get(row_id)

    def for_session(self, session_uuid: str, states_in: Optional[AbstractSet[str]] = None) -> List[Row]:
        if states_in is None:
            return self._rows(f"SELECT {_COLUMNS} FROM chat_rows WHERE session_uuid = ? ORDER BY seq", (session_uuid,))
        marks = ", ".join("?" * len(states_in))
        return self._rows(f"SELECT {_COLUMNS} FROM chat_rows WHERE session_uuid = ? AND state IN ({marks}) ORDER BY seq",
                          (session_uuid, *sorted(states_in)))

    def recent(self, session_uuid: str, limit: int) -> List[Row]:
        return self._rows(f"SELECT {_COLUMNS} FROM (SELECT {_COLUMNS} FROM chat_rows WHERE session_uuid = ? ORDER BY seq DESC LIMIT ?) ORDER BY seq",
                          (session_uuid, int(limit)))

    def pending(self, session_uuid: str) -> List[Row]:
        return self.for_session(session_uuid, frozenset({states.QUEUED}))

    def claimed_events(self, session_uuid: str) -> AbstractSet[str]:
        held = self._rows("SELECT queue_event, bound_event FROM chat_rows WHERE session_uuid = ?", (session_uuid,))
        return {event for row in held for event in (row["queue_event"], row["bound_event"]) if event}

    def set_status(self, row_ids: Sequence[str], status: str, *, reason: Optional[str] = None, batch_id: Optional[str] = None,
                   only_from: Sequence[str] = (), unless_reason: Sequence[str] = ()) -> List[str]:
        if not row_ids:
            return []
        ids = ", ".join("?" * len(row_ids))
        guard, args = "", [*row_ids]
        if only_from:
            allowed = sorted({_state_of(s) for s in only_from})
            guard, args = f" AND state IN ({', '.join('?' * len(allowed))})", [*row_ids, *allowed]
        if unless_reason:
            guard += f" AND (reason IS NULL OR reason NOT IN ({', '.join('?' * len(unless_reason))}))"
            args = [*args, *unless_reason]
        with closing(self._storage.connect(True)) as conn:
            moved = conn.execute(f"UPDATE chat_rows SET state = ?, reason = ?, updated_at = ? WHERE id IN ({ids}){guard} RETURNING id",
                                 [_state_of(status), reason, self._clock(), *args]).fetchall()
            conn.commit()
        return [r[0] for r in moved]

    def supersede_and_insert(self, old_id: str, only_from: Sequence[str], reason: str, row: Row) -> Optional[Row]:
        now = self._clock()
        allowed = sorted({_state_of(st) for st in only_from})
        fields = {**row, "created_at": now, "updated_at": now}
        names = [n for n in ROW_FIELDS if n != "seq" and n in fields]
        with closing(self._storage.connect(True)) as conn:
            moved = conn.execute(f"UPDATE chat_rows SET state = ?, reason = ?, offer = NULL, updated_at = ? WHERE id = ? "
                                 f"AND state IN ({', '.join('?' * len(allowed))}) RETURNING id",
                                 [_state_of(states.SUPERSEDED), reason, now, old_id, *allowed]).fetchall()
            if not moved:
                conn.rollback()
                return None
            conn.execute(f"INSERT INTO chat_rows ({_quoted(names)}) VALUES ({', '.join('?' * len(names))})", [fields[n] for n in names])
            conn.commit()
        return self.get(row["id"])

    def sessions_with(self, states_in: AbstractSet[str]) -> List[str]:
        marks = ", ".join("?" * len(states_in))
        return [r["session_uuid"] for r in self._rows(
            f"SELECT DISTINCT session_uuid FROM chat_rows WHERE state IN ({marks})", sorted(states_in))]

    def awaiting(self, reason: str) -> List[Row]:
        return self._rows(f"SELECT {_COLUMNS} FROM chat_rows WHERE state = ? AND reason = ? ORDER BY seq", (states.QUEUED, reason))

    def queued(self, session_uuid: Optional[str] = None) -> List[Row]:
        scope, args = ("", ()) if session_uuid is None else (" AND session_uuid = ?", (session_uuid,))
        return self._rows(f"SELECT {_COLUMNS} FROM chat_rows WHERE state = ?{scope} ORDER BY seq", (states.QUEUED, *args))
