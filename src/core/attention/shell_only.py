
from __future__ import annotations

import threading
from typing import Dict, Iterable, Mapping, Optional, Sequence, Set, Tuple

from src.core.agent_manifests.engine import cli_name, manifests
from src.core.background_work.measured import ProcessSnapshot
from src.core.background_work.tree import is_agent_command
from src.core.session_status import KNOWN_SHELL_COMMANDS

FAMILY_SHELL: str = "shell"

_MAX_HOPS: int = 64


def _is_shell(command: str) -> bool:
    argv0 = (command or "").split(" ", 1)[0].rsplit("/", 1)[-1].lstrip("-")
    return argv0 in KNOWN_SHELL_COMMANDS


def children_map(parents: Mapping[int, int]) -> Dict[int, Tuple[int, ...]]:
    built: Dict[int, list] = {}
    for pid, ppid in parents.items():
        built.setdefault(ppid, []).append(pid)
    return {ppid: tuple(kids) for ppid, kids in built.items()}


class _TableMaps:

    _SLOTS = 2

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: list = []

    def of(self, snapshot: ProcessSnapshot) -> Dict[int, Tuple[int, ...]]:
        with self._lock:
            for held, kids in self._held:
                if held is snapshot:
                    return kids
        built = children_map(snapshot.parents)
        with self._lock:
            self._held = ([(snapshot, built)] + self._held)[: self._SLOTS]
        return built


_MAPS = _TableMaps()


def _tree_pids(roots: Iterable[int], snapshot: ProcessSnapshot) -> Set[int]:
    kids = _MAPS.of(snapshot)
    found: Set[int] = set(roots)
    frontier = list(found)
    for _ in range(_MAX_HOPS - 1):
        frontier = [child for pid in frontier for child in kids.get(pid, ()) if child not in found]
        if not frontier:
            break
        found.update(frontier)
    return found


def pane_runs_only_shell(pane_pid: Optional[int], snapshot: ProcessSnapshot) -> Optional[bool]:
    if pane_pid is None or not snapshot.ok or pane_pid not in snapshot.commands:
        return None
    return all(_is_shell(snapshot.commands[pid]) for pid in _tree_pids([pane_pid], snapshot) if pid in snapshot.commands)


_AGENT_PATH_MARKERS: Tuple[str, ...] = ("/claude/versions/", "/@anthropic-ai/claude-code", "/@openai/codex")

_AGENT_PROGRAMS: frozenset = frozenset({"claude", "codex", "agy"})


def is_agent_process(command: str) -> bool:
    if is_agent_command(command):
        return True
    program = cli_name(command or "")
    if program in _AGENT_PROGRAMS or any(program in m.names for m in manifests()):
        return True
    return any(marker in (command or "") for marker in _AGENT_PATH_MARKERS)


def panes_run_no_agent(pane_pids: Sequence[Optional[int]], snapshot: ProcessSnapshot) -> Optional[bool]:
    pids = list(pane_pids)
    if not pids or not snapshot.ok or any(p is None or p not in snapshot.commands for p in pids):
        return None
    return not any(is_agent_process(snapshot.commands[pid]) for pid in _tree_pids(pids, snapshot) if pid in snapshot.commands)


SHELL_READINGS_REQUIRED: int = 2


class ShellSettle:

    def __init__(self) -> None:
        self._held: Dict[str, Tuple[object, int]] = {}
        self._lock = threading.Lock()

    def settled(self, session_id: str, measured: Optional[bool], snapshot: object) -> bool:
        with self._lock:
            if measured is not True:
                self._held.pop(session_id, None)
                return False
            last, streak = self._held.get(session_id, (None, 0))
            if snapshot is not last:
                streak += 1
            self._held[session_id] = (snapshot, streak)
            return streak >= SHELL_READINGS_REQUIRED

    def retain_only(self, session_ids: Iterable[str]) -> None:
        keep = set(session_ids)
        with self._lock:
            self._held = {k: v for k, v in self._held.items() if k in keep}
