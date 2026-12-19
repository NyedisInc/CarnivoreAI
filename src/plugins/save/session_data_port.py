
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import structlog

from src.plugins.save.offload import constants as C
from src.plugins.save.offload.eligibility import ConversationVerdict, Evaluator
from src.plugins.save.offload.ledger import Entry, Ledger, LedgerUnreadable
from src.plugins.save.service import RUNTIME
from src.plugins.save.vault import retention
from src.plugins.save.vault.location import VaultUnavailable
from src.plugins.save.vault.units import Scanner
from src.plugins.sdk import session_chains, vault_sources
from src.plugins.sdk.session_data import (BACKUP_BEHIND, BACKUP_COVERED, BACKUP_NONE, REASON_LEDGER_UNREADABLE, REASON_SESSIONS_UNREADABLE, REASON_VAULT_UNAVAILABLE,
                                          SaveSessionData, SaveSessionFacts)

logger = structlog.get_logger()

_SEVERITY: Tuple[str, ...] = (C.STATE_FAILED, C.STATE_CONFLICT, C.STATE_RESTORING, C.STATE_OFFLOADING, C.STATE_OFFLOADED)


def backup_of(conversations: List[ConversationVerdict]) -> Optional[str]:
    present = [v for v in conversations if v.on_disk]
    if not present:
        return None
    kinds = {BACKUP_NONE if C.REASON_NO_VAULT_POINT in v.reasons else BACKUP_BEHIND if C.REASON_VAULT_BEHIND in v.reasons else BACKUP_COVERED for v in present}
    if kinds == {BACKUP_COVERED}:
        return BACKUP_COVERED
    return BACKUP_NONE if kinds == {BACKUP_NONE} else BACKUP_BEHIND


def _offload_facts(entries: List[Entry]) -> Dict[str, Any]:
    state = next(s for s in _SEVERITY if s in {e.state for e in entries})
    at = max(e.offloaded_at for e in entries)
    held = any(e.holding_dir and e.purged_at is None for e in entries)
    return {"offload_state": state, "offloaded_at": at or None, "hold_until": (at + C.HOLD_SECONDS) if at and held else None, "offloaded_bytes": sum(e.bytes for e in entries)}


def history_of(chains: Mapping[str, Tuple[str, ...]], current: Mapping[str, Optional[str]]) -> Dict[str, str]:
    holders: Dict[str, List[str]] = {}
    for session, chain in chains.items():
        for conversation in chain:
            if conversation != current.get(session):
                holders.setdefault(conversation, []).append(session)
    return {s: others[0] for s, c in current.items() if c and len(others := [t for t in holders.get(c, ()) if t != s]) == 1}


def _conversations(verdicts: Sequence[ConversationVerdict], entries: Sequence[Entry]) -> Tuple[Tuple[str, int, bool], ...]:
    seen: Dict[str, Tuple[str, int, bool]] = {v.conversation_id: (v.conversation_id, v.bytes, False) for v in verdicts if v.on_disk}
    for entry in entries:
        seen.setdefault(entry.conversation_id, (entry.conversation_id, entry.bytes, True))
    return tuple(seen.values())


class SessionData:

    def read(self) -> SaveSessionData:
        try:
            snapshot = session_chains.read_snapshot()
        except session_chains.SessionChainsUnreadable as exc:
            logger.warning("session_data_sessions_unreadable", error=str(exc)[:200])
            return SaveSessionData(unavailable=REASON_SESSIONS_UNREADABLE)
        try:
            vault = RUNTIME.vault()
        except VaultUnavailable as exc:
            logger.warning("session_data_vault_unavailable", error=str(exc)[:200])
            return SaveSessionData(unavailable=REASON_VAULT_UNAVAILABLE)
        sources = RUNTIME.sources()
        try:
            ledger = Ledger(vault.root, sources.state_dir).read().values()
        except LedgerUnreadable as exc:
            logger.warning("session_data_ledger_unreadable", error=str(exc)[:200])
            return SaveSessionData(unavailable=REASON_LEDGER_UNREADABLE)
        evaluator = Evaluator(snapshot, session_chains.RunningScan(frozenset(), 0), Scanner(sources), vault, time.time())
        by_session: Dict[str, List[Entry]] = {}
        for entry in ledger:
            for session in entry.group:
                by_session.setdefault(session, []).append(entry)
        names = _project_names(sources.state_dir)
        facts: Dict[str, SaveSessionFacts] = {}
        history = history_of(evaluator.chains.chains, {s.session_uuid: s.claude_session_uuid for s in snapshot.sessions})
        for s in snapshot.sessions:
            if s.host_key != "local":
                continue
            verdict = evaluator.session(s.session_uuid)
            out = _offload_facts(by_session[s.session_uuid]) if s.session_uuid in by_session else {}
            on_disk = [c for c in (verdict.conversations if verdict else ()) if c.on_disk]
            backup = BACKUP_COVERED if out.get("offload_state") == C.STATE_OFFLOADED and not on_disk else backup_of(list(verdict.conversations) if verdict else [])
            facts[s.session_uuid] = SaveSessionFacts(s.session_uuid, s.title, names.get(s.project_id) if s.project_id is not None else None,
                                                     sum(c.bytes for c in on_disk) if on_disk else None, backup, project_id=s.project_id, created_epoch=s.created_epoch,
                                                     last_active_epoch=s.last_active_epoch, conversations=_conversations(verdict.conversations if verdict else (), by_session.get(s.session_uuid, ())),
                                                     history_of=history.get(s.session_uuid), **out)
        for session, entries in by_session.items():
            if session not in facts:
                facts[session] = SaveSessionFacts(session, backup=BACKUP_COVERED, conversations=_conversations((), entries), **_offload_facts(entries))
        return SaveSessionData(sessions=facts, vault_bytes=_vault_bytes(vault.root))


def _project_names(state_dir: Path) -> Dict[int, str]:
    try:
        return vault_sources.project_names(state_dir)
    except vault_sources.SourceUnavailable as exc:
        logger.warning("session_data_projects_unreadable", error=str(exc)[:200])
        return {}


def _vault_bytes(root: Path) -> Optional[int]:
    used = retention.read_state(root).get("used_bytes")
    return int(used) if isinstance(used, (int, float)) else None
