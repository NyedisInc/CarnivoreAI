
from __future__ import annotations

import os
import signal
import subprocess
import threading
from typing import Callable, List, Set

import structlog

from src.core.codex_helpers import constants as K

logger = structlog.get_logger(__name__)

_lock = threading.Lock()
_unkilled: List["subprocess.Popen[bytes]"] = []
_logged: Set[int] = set()


def _signal_group(proc: "subprocess.Popen[bytes]", killpg: Callable[[int, int], None],
                  getpgid: Callable[[int], int]) -> None:
    try:
        if getpgid(proc.pid) == proc.pid:
            killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        return
    except OSError as exc:
        logger.warning("codex_probe_signal_failed", pid=proc.pid, error=str(exc))


def _retry_unkilled(killpg: Callable[[int, int], None], getpgid: Callable[[int], int]) -> None:
    with _lock:
        waiting = list(_unkilled)
    for old in waiting:
        if old.poll() is not None:
            with _lock:
                if old in _unkilled:
                    _unkilled.remove(old)
            continue
        _signal_group(old, killpg, getpgid)


def stop_child(proc: "subprocess.Popen[bytes]", *, killpg: Callable[[int, int], None] = os.killpg,
               getpgid: Callable[[int], int] = os.getpgid) -> bool:
    _retry_unkilled(killpg, getpgid)
    if proc.poll() is None:
        _signal_group(proc, killpg, getpgid)
    try:
        proc.wait(timeout=K.REAP_TIMEOUT_SECONDS)
        return True
    except subprocess.TimeoutExpired:
        with _lock:
            _unkilled.append(proc)
            first = proc.pid not in _logged
            _logged.add(proc.pid)
        if first:
            logger.warning("codex_probe_child_unkillable", pid=proc.pid)
        return False
