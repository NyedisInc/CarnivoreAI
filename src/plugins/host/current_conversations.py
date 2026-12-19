
from __future__ import annotations

from typing import Callable, Dict, Iterable, Mapping, Optional

from src.core.attention.record_identity import RecordIdentity, read_lstarts
from src.core.attention.registry_index import pid_is_running, read_registry_index
from src.core.attention.registry_record import REG_OK, RegistryRecord

LstartReader = Callable[[Iterable[int]], Optional[Dict[int, str]]]


def current_by_tmux(index: Mapping[str, RegistryRecord], *, is_running: Callable[[Optional[int]], Optional[bool]] = pid_is_running,
                    lstarts: LstartReader = read_lstarts) -> Dict[str, str]:
    candidates = {name: r for name, r in index.items()
                  if r.verdict == REG_OK and r.session_uuid and r.pid is not None and r.proc_start and is_running(r.pid) is True}
    if not candidates:
        return {}
    identity = RecordIdentity(lstarts=lstarts)
    identity.refresh((r.pid, r.proc_start) for r in candidates.values() if r.pid is not None and r.proc_start)
    return {name: str(r.session_uuid) for name, r in candidates.items() if identity.proven(r.pid, r.proc_start) is True}


def read_current_by_tmux() -> Dict[str, str]:
    return current_by_tmux(read_registry_index())
