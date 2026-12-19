
from __future__ import annotations

from typing import FrozenSet, Optional, Sequence, Tuple

from src.plugins.sdk import ports

PORT = "core.session_wakes"


class SessionWakesUnreadable(RuntimeError):
    pass


def scheduled(sessions: Sequence[Tuple[str, Optional[int]]]) -> Optional[FrozenSet[str]]:
    port = ports.get(PORT)
    if not sessions:
        return frozenset()
    if port is None:
        return None
    try:
        return frozenset(port.scheduled(list(sessions)))
    except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
        raise SessionWakesUnreadable(type(exc).__name__) from exc
