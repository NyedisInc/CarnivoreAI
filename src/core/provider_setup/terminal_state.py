
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence, Tuple

from src.core.attention.agy_conversation import agy_pid_under
from src.core.attention.pane_agent_proof import read_process_group
from src.core.claude_resume_argv import ProcessRow, list_process_table

GroupReader = Callable[[int], Optional[Tuple[int, int]]]
TableReader = Callable[[], Optional[Sequence[ProcessRow]]]


def is_live(manager: Any, session_id: str) -> bool:
    backend = manager._registry.backends.get(session_id)
    return manager._registry.sessions.get(session_id) is not None and backend is not None and bool(backend.is_alive())


def has_ended(
    manager: Any,
    session_id: str,
    *,
    runs_agy: bool = False,
    read_group: Optional[GroupReader] = None,
    read_table: Optional[TableReader] = None,
) -> bool:
    if not is_live(manager, session_id):
        return True
    sidecars = manager._sidecars
    if session_id in sidecars.pending_installs or session_id in sidecars.pending_logins:
        return False
    pid = getattr(manager._registry.backends.get(session_id), "pid", None)
    if not isinstance(pid, int):
        return False
    if runs_agy:
        rows = (read_table or list_process_table)()
        if rows is None:
            return False
        return agy_pid_under(pid, {r.pid: r.ppid for r in rows}, {r.pid: r.command for r in rows}) is None
    group = (read_group or read_process_group)(pid)
    return group is not None and group[1] > 0 and group[0] == group[1]
