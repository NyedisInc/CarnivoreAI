
from __future__ import annotations

from typing import Any, Dict, Optional, Set

from src.core.hosts.identity import REMOTE_ID_PREFIX

RUN_KIND = "run"


class RunIndex:

    def __init__(self) -> None:
        self._names: Dict[str, str] = {}
        self._name_set: Set[str] = set()
        self._reserved: Set[str] = set()

    def reserve(self, session_id: str) -> None:
        self._reserved.add(session_id)

    def release(self, session_id: str) -> None:
        self._reserved.discard(session_id)

    def link(self, run_id: str, tmux_name: str) -> None:
        self.unlink(run_id)
        self._names[run_id] = tmux_name
        self._name_set.add(tmux_name)

    def unlink(self, run_id: str) -> None:
        name = self._names.pop(run_id, None)
        if name is not None:
            self._name_set.discard(name)

    def tmux_names(self) -> Set[str]:
        return set(self._name_set)

    def is_hidden_name(self, tmux_name: Optional[str]) -> bool:
        return bool(tmux_name and tmux_name in self._name_set)

    def is_hidden_session(self, session: Any) -> bool:
        if session.id.startswith(REMOTE_ID_PREFIX):
            return False
        return session.id in self._reserved or self.is_hidden_name(getattr(session, "tmux_session", None))
