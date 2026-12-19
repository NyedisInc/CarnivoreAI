
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from src.core.stuck import constants as C


def iso_second(moment: Optional[datetime]) -> Optional[str]:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if moment else None


def command_identity(command: str) -> str:
    return "cmd:" + hashlib.sha256(" ".join((command or "").split()).encode("utf-8", "replace")).hexdigest()


def agent_identity(agent_id: str) -> str:
    return "agent:" + agent_id


def item_key(identity: str, kind: str = "", ident: str = "", since: Optional[datetime] = None) -> str:
    basis = identity or "occurrence\0%s\0%s\0%s" % (kind, ident, iso_second(since) or "")
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[: C.EXPECTED_KEY_CHARS]


@dataclass(frozen=True)
class StuckItem:

    kind: str
    since: Optional[datetime]
    detail: str
    pids: Tuple[int, ...] = ()
    ident: str = ""
    match_text: str = ""
    identity: str = ""

    @property
    def key(self) -> str:
        fallback = command_identity(self.match_text) if self.kind in C.COMMAND_KINDS and self.match_text else ""
        return item_key(self.identity or fallback, self.kind, self.ident, self.since)

    def to_wire(self) -> Dict[str, Any]:
        return {"id": self.key, "kind": self.kind, "since": iso_second(self.since), "detail": self.detail, "pids": list(self.pids)}
