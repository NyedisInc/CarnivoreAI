
from __future__ import annotations

from typing import Dict, Optional

_held: Dict[str, str] = {}


def acquire(tmux_name: str, job_id: str) -> bool:
    if _held.get(tmux_name, job_id) != job_id:
        return False
    _held[tmux_name] = job_id
    return True


def release(tmux_name: str, job_id: str) -> None:
    if _held.get(tmux_name) == job_id:
        del _held[tmux_name]


def holder(tmux_name: Optional[str]) -> Optional[str]:
    return _held.get(tmux_name) if tmux_name else None
