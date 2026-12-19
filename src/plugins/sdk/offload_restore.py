
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol

from src.plugins.sdk import ports

PORT = "save.offload_restore"


@dataclass(frozen=True)
class OffloadRestoreResult:

    ok: bool
    status: str
    detail: str = ""


class OffloadRestorePort(Protocol):

    def restore_conversation(self, conversation_id: str) -> OffloadRestoreResult:
        pass


def get() -> Optional[OffloadRestorePort]:
    return ports.get(PORT)


__all__ = ["OffloadRestorePort", "OffloadRestoreResult", "PORT", "get"]
