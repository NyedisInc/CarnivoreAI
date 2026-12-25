
from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import structlog

from src.core.safe_io.readonly_db import READONLY_TIMEOUT_LONG_S, connect_readonly
from src.core.db import connect
from src.core.transcript_corpus_discover import CorpusEntry, DiscoveryOutcome
from src.core.transcript_manifest import constants as K
from src.core.transcript_manifest import gone_guard
from src.core.transcript_manifest import store
from src.core.transcript_manifest.scan import Observed, ScanResult, scan

logger = structlog.get_logger(__name__)

_UUID_CHARS = 36


@dataclass(frozen=True)
class Walk:

    observed: List[Observed]
    complete_roots: List[str]
    unreadable_roots: List[str]
    unreadable_dirs: int = 0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _root_of(path: str, source: str) -> str:
    return sys.intern(path[: len(path) - len(source) - 1])


def claude_observed(entry: CorpusEntry) -> Observed:
    path, source = entry.abs_path, entry.source_path
    parts = source.split("/")
    if entry.kind == "subagent":
        kind, conv = K.KIND_SUBAGENT, (parts[1] if len(parts) > 1 else None)
    elif entry.kind == "session":
        kind, conv = K.KIND_CONVERSATION, _stem(parts[-1])
    else:
        kind, conv = K.KIND_OTHER, None
    return Observed(path, K.FAMILY_CLAUDE, _root_of(path, source), source, conv, kind)


def _stem(name: str) -> str:
    dot = name.rfind(".")
    return name[:dot] if 0 < dot < len(name) - 1 else name


def codex_observed(entry: CorpusEntry) -> Observed:
    path, source = entry.abs_path, entry.source_path
    return Observed(path, K.FAMILY_CODEX, _root_of(path, source), source, _stem(entry.name)[-_UUID_CHARS:], K.KIND_CONVERSATION)


def agy_observed(conversation: dict, root: str) -> Observed:
    return Observed(conversation["path"], K.FAMILY_AGY, root, f"brain/{conversation['id']}/.system_generated/logs/transcript.jsonl",
                    conversation["id"], K.KIND_CONVERSATION)


def _resolved(root: Path) -> str:
    return str(Path(root).expanduser().resolve())


def _codex_session_roots(codex_home: Optional[str]) -> List[Path]:
    import os
    from src.core.attention.codex_gather import DEFAULT_CODEX_HOME

    if codex_home is not None:
        if not codex_home:
            return []
        sessions = Path(codex_home) / "sessions"
        return [sessions] if sessions.is_dir() else []
    candidates: List[Path] = [Path(DEFAULT_CODEX_HOME) / "sessions"]
    try:
        from src.config import settings
        from src.config.provider_accounts import profile_dir_for
        from src.core.provider_ledger import accounts_store

        config_path = Path(settings.auth_config_file).expanduser()
        for account in accounts_store.list_accounts(config_path):
            if account.provider != "codex":
                continue
            profile = profile_dir_for(account)
            if profile:
                candidates.append(Path(os.path.expanduser(profile)) / "sessions")
    except (FileNotFoundError, ValueError, OSError):
        pass
    roots: List[Path] = []
    seen = set()
    for candidate in candidates:
        try:
            if not candidate.is_dir():
                continue
            real = os.path.realpath(candidate)
        except OSError:
            continue
        if real in seen:
            continue
        seen.add(real)
        roots.append(candidate)
    return roots


def walk(claude_roots: Optional[Sequence[Path]] = None, codex_home: Optional[str] = None) -> Walk:
    from src.core.claude_config.transcript_roots import claude_transcript_roots
    from src.core.stats.discovery_shared import merged_claude_discovery, shared_discovery

    roots: Tuple[Path, ...] = tuple(claude_roots) if claude_roots is not None else claude_transcript_roots()
    observed: List[Observed] = []
    complete: List[str] = []
    unreadable: List[str] = []
    dirs = [0]

    def _account(outcome: DiscoveryOutcome, names: List[str]) -> None:
        (unreadable if outcome.unreadable_count else complete).extend(names)
        dirs[0] += outcome.unreadable_count

    claude = merged_claude_discovery(roots, fresh=True)
    observed.extend(claude_observed(e) for e in claude.entries)
    _account(claude, [_resolved(r) for r in roots if Path(r).is_dir()])
    for sessions in _codex_session_roots(codex_home):
        codex = shared_discovery("codex", sessions, fresh=True)
        observed.extend(codex_observed(e) for e in codex.entries)
        _account(codex, [_resolved(sessions)])
    if codex_home is None:
        from src.core.agy import transcripts as agy_transcripts

        brain = agy_transcripts.AGY_HOME / "brain"
        if brain.is_dir():
            observed.extend(agy_observed(c, str(brain)) for c in agy_transcripts.iter_conversations())
            complete.append(_resolved(brain))
    return Walk(observed, complete, unreadable, dirs[0])


def refresh(db_path: Path, *, write: bool = True, claude_roots: Optional[Sequence[Path]] = None,
            codex_home: Optional[str] = None, conn: Optional[sqlite3.Connection] = None) -> ScanResult:
    found = walk(claude_roots, codex_home)
    now = utc_now()
    if conn is not None:
        return _scan_on(conn, found, now, write, Path(db_path).parent)
    if write:
        opened = connect(Path(db_path), create=False)
    else:
        opened = connect_readonly(db_path, timeout=READONLY_TIMEOUT_LONG_S)
    with closing(opened):
        return _scan_on(opened, found, now, write, Path(db_path).parent)


def _scan_on(conn: sqlite3.Connection, found: Walk, now: str, write: bool, state_dir: Path) -> ScanResult:
    result = scan(store.load_scan_rows(conn, (obs.path for obs in found.observed)), found.observed,
                  complete_roots=found.complete_roots, unreadable_roots=found.unreadable_roots, now=now)
    result.discovery_unreadable = found.unreadable_dirs
    if write and store.table_present(conn):
        store.persist(conn, result, now)
        gone_guard.audit(state_dir, conn, result.removed)
    logger.info("transcript_manifest_scan", write=write, **{k: v for k, v in result.counts.items()},
                files=len(result.present), unreadable_roots=len(found.unreadable_roots))
    return result


def claude_entries(result: ScanResult) -> List[CorpusEntry]:
    kinds = {K.KIND_CONVERSATION: "session", K.KIND_SUBAGENT: "subagent"}
    return [CorpusEntry(r.path.rpartition("/")[0], *r.source_path.rsplit("/", 1), kinds[r.kind])
            for r in result.present if r.family == K.FAMILY_CLAUDE and r.kind in kinds]
