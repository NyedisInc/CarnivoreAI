
from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, Optional, Set, Tuple
from urllib.parse import quote

import structlog

from src.core.retention.scratch_owner import ConversationBook

logger = structlog.get_logger()
_UUID_LEN = 36
ARCHIVE_GRACE_SECONDS = 7 * 86400


def transcript_files(projects_roots: Iterable[Path]) -> Tuple[Dict[str, Path], bool]:
    found: Dict[str, Path] = {}
    complete = True
    for root in projects_roots:
        try:
            projects = [p for p in root.iterdir() if p.is_dir()]
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            complete = False
            continue
        for project in projects:
            try:
                for entry in project.iterdir():
                    if entry.suffix == ".jsonl" and len(entry.stem) == _UUID_LEN:
                        found.setdefault(entry.stem, entry)
            except OSError:
                complete = False
    return found, complete


def _recently_archived(archived_at: Optional[str], now: float) -> bool:
    if archived_at is None or str(archived_at).strip() == "":
        return True
    text = str(archived_at).strip()
    try:
        when = float(text) if text.replace(".", "", 1).isdigit() else datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return True
    return now - when < ARCHIVE_GRACE_SECONDS


def read_rows(db_path: Path, now: Optional[float] = None) -> Optional[Dict[str, Set[str]]]:
    if not db_path.is_file():
        return None
    now = time.time() if now is None else now
    from src.core.safe_io.readonly_db import READONLY_TIMEOUT_DEFAULT_S, connect_readonly

    try:
        conn = connect_readonly(db_path, timeout=READONLY_TIMEOUT_DEFAULT_S)
        try:
            rows = conn.execute("SELECT claude_session_uuid, archived_at FROM sessions "
                                "WHERE claude_session_uuid IS NOT NULL AND claude_session_uuid != ''").fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        logger.warning("retention_scratch_book_unreadable", error=str(exc))
        return None
    return {"kept": {u for u, at in rows if _recently_archived(at, now)}, "all": {u for u, _ in rows}}


def build_book(db_path: Path, projects_roots: Iterable[Path], now: Optional[float] = None) -> Optional[ConversationBook]:
    rows = read_rows(db_path, now)
    if rows is None:
        return None
    transcripts, complete = transcript_files(projects_roots)
    return ConversationBook(kept=frozenset(rows["kept"]), known=frozenset(rows["all"] | set(transcripts)),
                            transcripts=transcripts, complete=complete)
