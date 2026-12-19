
from __future__ import annotations

from typing import FrozenSet


class SessionOriginsUnreadable(RuntimeError):
    pass


def unnamed_agent_made() -> FrozenSet[str]:
    from src.plugins.host import session_origins  # noqa: PLC0415

    return session_origins.unnamed_agent_made()
