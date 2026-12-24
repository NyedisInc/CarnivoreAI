
from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from typing import Optional, Tuple

import structlog

from src.core.attention import codex_read_cache, fs_event_index
from src.core.attention.codex_reader import (
    CodexEvidence,
    CodexRecordFacts,
    CodexTranscriptFacts,
)
from src.core.attention.codex_stores import (
    _connect_ro,
    latest_history_db,
    latest_state_db,
    read_codex_record,
    read_codex_transcript,
    writer_lock_live,
)

logger = structlog.get_logger()

DEFAULT_CODEX_HOME = os.path.expanduser("~/.codex")


def rollout_path_for(codex_home: str, thread_uuid: str) -> Optional[str]:
    state_db = latest_state_db(codex_home)
    if state_db is not None:
        stored = codex_read_cache.remembered_db_read(
            state_db, ("rollout_path", thread_uuid), lambda: _stored_rollout_path(state_db, thread_uuid)
        )
        if stored:
            return os.path.expanduser(str(stored))
    return rollout_path_in_sessions(codex_home, thread_uuid)


def _stored_rollout_path(state_db: str, thread_uuid: str) -> Tuple[Optional[str], bool]:
    con = _connect_ro(state_db)
    if con is None:
        return None, False
    try:
        row = con.execute("SELECT rollout_path FROM threads WHERE id = ?", (thread_uuid,)).fetchone()
        return (row[0] if row is not None else None), True
    except sqlite3.Error as exc:
        logger.debug("codex_state_db_read_failed", state_db=state_db, thread_uuid=thread_uuid, error=str(exc))
        return None, False
    finally:
        con.close()


def rollout_path_in_sessions(codex_home: str, thread_uuid: str) -> Optional[str]:
    index = fs_event_index.current()
    sessions_root = os.path.join(os.path.expanduser(codex_home), "sessions")
    if index is not None and index.ready and index.covers(sessions_root):
        copies = index.paths(thread_uuid, fs_event_index.CODEX)
        prefix = os.path.abspath(sessions_root) + os.sep
        here = [p for p in copies if p.startswith(prefix)] or [
            p for p in copies if p.startswith(os.path.realpath(sessions_root) + os.sep)
        ]
        for path in sorted(here, reverse=True):
            if os.path.isfile(path):
                return path
        for other in copies:
            twin = os.path.join(sessions_root, *other.split(os.sep)[-4:])
            if os.path.isfile(twin):
                return twin
        if index.complete(sessions_root):
            return None
    return codex_read_cache.remembered_rollout(
        codex_home, thread_uuid, lambda: _walk_sessions(codex_home, thread_uuid)
    )


def _walk_sessions(codex_home: str, thread_uuid: str) -> Optional[str]:
    suffix = "-%s.jsonl" % thread_uuid
    listed = codex_read_cache.rollout_listing(os.path.join(codex_home, "sessions"))
    return next((path for path in reversed(listed) if path.endswith(suffix)), None)


def gather_codex_evidence(
    thread_uuid: Optional[str],
    *,
    codex_home: Optional[str] = None,
    now: datetime,
) -> Optional[CodexEvidence]:
    if not thread_uuid:
        return None
    home = codex_home or DEFAULT_CODEX_HOME
    try:
        rollout_path = rollout_path_for(home, thread_uuid)
        rollout_size = None
        if rollout_path is not None:
            try:
                rollout_size = os.path.getsize(rollout_path)
            except OSError:
                rollout_size = None
        db = latest_history_db(home)
        lock_live = writer_lock_live(home, thread_uuid)
        record = (
            read_codex_record(
                db, thread_uuid, lock_live=lock_live, rollout_size=rollout_size
            )
            if db is not None
            else CodexRecordFacts()
        )
        transcript = (
            read_codex_transcript(rollout_path, now=now)
            if rollout_path is not None
            else CodexTranscriptFacts(
                readable=False, detail="no codex rollout path resolved"
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("codex_gather_failed", uuid=thread_uuid, error=str(exc))
        return CodexEvidence(detail="codex gather failed: %s" % exc)
    return CodexEvidence(
        record=record,
        transcript=transcript,
        pane=None,
        detail="codex evidence gathered from %s" % home,
    )
