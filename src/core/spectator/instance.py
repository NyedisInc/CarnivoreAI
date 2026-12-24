
from __future__ import annotations

import subprocess
import time
from typing import Any, Optional

import structlog

logger = structlog.get_logger()

RECHECK_SECONDS: float = 1.0


def needs_instance(session_id: str) -> bool:
    return session_id.startswith(("adopted:", "remote:"))


async def tmux_instance(backend: Any) -> Optional[str]:
    if backend is None:
        return None
    try:
        created = await backend.session_created_epoch()
    except (AttributeError, OSError, RuntimeError, TimeoutError, subprocess.TimeoutExpired) as exc:
        logger.warning("spectator_instance_unreadable", error=str(exc))
        return None
    return None if created is None else f"{created}:{backend.tmux_session}"


class InstanceGate:

    def __init__(self, link_id: str, expected: str) -> None:
        self._link_id = link_id
        self._expected = expected
        self._backend: Any = None
        self._checked_at = 0.0
        self._holds: Optional[bool] = None

    async def holds(self, backend: Any, *, fresh: bool = False) -> bool:
        now = time.monotonic()
        if fresh or self._holds is None or backend is not self._backend or now - self._checked_at >= RECHECK_SECONDS:
            holds = await tmux_instance(backend) == self._expected
            if holds is False and self._holds is not False:
                logger.info("relay_link_session_replaced", link_id=self._link_id)
            self._backend, self._checked_at, self._holds = backend, now, holds
        return self._holds
