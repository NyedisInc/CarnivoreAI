
from __future__ import annotations

import sys
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import structlog

from src.core.auto_sleep import pane_ports
from src.core.background_work import linux_proc
from src.core.conversation_writers import MeasureError

logger = structlog.get_logger()


def pid_holds_listener(pid: int) -> bool:
    if sys.platform.startswith("linux"):
        return linux_proc.pid_holds_listener(pid)
    return pane_ports.pid_holds_listener(pid)


TTL_SECONDS: float = 30.0

MAX_ENTRIES: int = 512


class ServerProbe:

    def __init__(
        self,
        holds_listener: Callable[[int], bool] = pid_holds_listener,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._holds = holds_listener
        self._clock = clock
        self._lock = threading.Lock()
        self._seen: Dict[Tuple[int, str], Tuple[float, Optional[bool]]] = {}

    def server_state(self, shell_pid: int, command: str, tree: List[int]) -> Optional[bool]:
        key = (shell_pid, command)
        now = self._clock()
        with self._lock:
            hit = self._seen.get(key)
        if hit is not None and now - hit[0] < TTL_SECONDS:
            return hit[1]
        try:
            answer: Optional[bool] = any(self._holds(pid) for pid in tree)
        except (MeasureError, OSError) as exc:
            logger.warning("background_server_probe_unavailable", shell_pid=shell_pid, error=str(exc))
            answer = hit[1] if hit is not None else None
        with self._lock:
            self._seen[key] = (now, answer)
            if len(self._seen) > MAX_ENTRIES:
                for old in sorted(self._seen, key=lambda k: self._seen[k][0])[: MAX_ENTRIES // 2]:
                    del self._seen[old]
        return answer

    def is_server(self, shell_pid: int, command: str, tree: List[int]) -> bool:
        return self.server_state(shell_pid, command, tree) is True


__all__ = ["MAX_ENTRIES", "ServerProbe", "TTL_SECONDS", "pid_holds_listener"]
