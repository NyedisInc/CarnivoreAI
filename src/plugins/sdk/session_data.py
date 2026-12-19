
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Protocol, Tuple

from src.plugins.sdk import ports

PORT = "save.session_data"

BACKUP_COVERED = "covered"
BACKUP_BEHIND = "behind"
BACKUP_NONE = "none"


REASON_SAVE_OFF = "save_off"
REASON_SESSIONS_UNREADABLE = "sessions_unreadable"
REASON_VAULT_UNAVAILABLE = "vault_unavailable"
REASON_LEDGER_UNREADABLE = "ledger_unreadable"


@dataclass(frozen=True)
class SaveSessionFacts:

    session_uuid: str
    title: Optional[str] = None
    project: Optional[str] = None
    bytes_on_disk: Optional[int] = None
    backup: Optional[str] = None
    offload_state: Optional[str] = None
    offloaded_at: Optional[float] = None
    hold_until: Optional[float] = None
    offloaded_bytes: Optional[int] = None
    project_id: Optional[int] = None
    created_epoch: Optional[float] = None
    last_active_epoch: Optional[float] = None
    conversations: Tuple[Tuple[str, int, bool], ...] = ()
    history_of: Optional[str] = None


@dataclass(frozen=True)
class SaveSessionData:

    sessions: Dict[str, SaveSessionFacts] = field(default_factory=dict)
    vault_bytes: Optional[int] = None
    unavailable: Optional[str] = None


class SessionDataPort(Protocol):

    def read(self) -> SaveSessionData:
        pass


def get() -> Optional[SessionDataPort]:
    return ports.get(PORT)


__all__ = ["BACKUP_BEHIND", "BACKUP_COVERED", "BACKUP_NONE", "PORT", "REASON_LEDGER_UNREADABLE", "REASON_SAVE_OFF", "REASON_SESSIONS_UNREADABLE", "REASON_VAULT_UNAVAILABLE", "SaveSessionData", "SaveSessionFacts", "SessionDataPort", "get"]
