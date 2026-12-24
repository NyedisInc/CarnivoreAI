
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Set, Tuple

import structlog

from src.core.db import transaction
from src.core.pack.transport import blobs

logger = structlog.get_logger()

SWEEP_SECONDS = 60.0
BACK_SECONDS = 3600.0
ABANDONED_SECONDS = 14 * 24 * 3600.0
awake: Callable[[], float] = time.monotonic

_GUARD = threading.Lock()
_LAST: Dict[Tuple[str, str], float] = {}
_BACK: Dict[Tuple[str, str], float] = {}


def moving_senders(conn: sqlite3.Connection) -> Set[str]:
    since = (datetime.now(timezone.utc) - timedelta(seconds=ABANDONED_SECONDS)).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
    return {row[0] for row in conn.execute(
        "SELECT DISTINCT source_install_id FROM pack_migrations WHERE role = 'target' AND state IN ('planned', 'applying', 'verifying') "
        "AND started_at > ?", (since,))}


def sweep(inbox: blobs.Inbox, sender: str, open_db: Callable[[], sqlite3.Connection]) -> List[str]:
    folder, now = str(inbox.directory), awake()
    with _GUARD:
        if now - _LAST.get((folder, sender), float("-inf")) < SWEEP_SECONDS:
            return []
        _LAST[(folder, sender)] = now
    with closing(open_db()) as conn:
        moving = moving_senders(conn)
        noted = [row[0] for row in conn.execute("SELECT blob_id FROM pack_blobs WHERE direction = 'in'")]
        here = inbox.held()
        newest: Dict[str, float] = {}
        for held in here.values():
            newest[held.peer] = max(held.written, newest.get(held.peer, 0.0))

        timed: Set[str] = set()

        def waited_for(blob_id: str, held: blobs.Held) -> bool:
            wall = time.time()
            if not held.peer or wall - held.written > ABANDONED_SECONDS:
                return False
            if held.peer in moving or wall - newest.get(held.peer, 0.0) < BACK_SECONDS:
                return True
            timed.add(blob_id)
            if held.peer == sender:
                _BACK.setdefault((folder, blob_id), now)
            back = _BACK.get((folder, blob_id))
            return back is None or now - back < BACK_SECONDS

        gone = inbox.purge_stale(waited_for)
        for key in [k for k in list(_BACK) if k[0] == folder and (k[1] not in timed or k[1] in gone)]:
            _BACK.pop(key, None)
        rows = [(blob_id,) for blob_id in noted if blob_id not in here or blob_id in gone]
        if rows:
            with transaction(conn):
                conn.executemany("DELETE FROM pack_blobs WHERE blob_id = ? AND direction = 'in'", rows)
    if gone:
        logger.info("pack_inbox_swept", removed=len(gone), sender=sender)
    return gone
