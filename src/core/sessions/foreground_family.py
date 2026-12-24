
from __future__ import annotations

import asyncio
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set

import structlog

from src.core.agent_manifests.engine import cli_name, known_cli_names
from src.core.background_work.tree import is_agent_command
from src.core.claude_resume_argv import MAX_TREE_DEPTH, ProcessRow, is_claude_command
from src.core.codex_process_infer import CODEX_FAMILY, is_codex_command
from src.core.session_agent_infer import CLAUDE_FAMILY
from src.core.session_agent_infer_apply import read_process_table

logger = structlog.get_logger()

TableReader = Callable[[], Optional[Sequence[ProcessRow]]]

OTHER = "other"


def _agent_family(command: str) -> Optional[str]:
    if is_claude_command(command):
        return CLAUDE_FAMILY
    if is_codex_command(command):
        return CODEX_FAMILY
    if is_agent_command(command) or (cli_name(command) or "") in known_cli_names():
        return OTHER
    return None


def nearest_families(root_pid: int, table: Sequence[ProcessRow]) -> Set[str]:
    children: Dict[int, List[ProcessRow]] = {}
    for row in table:
        children.setdefault(row.ppid, []).append(row)
    by_pid = {row.pid: row for row in table}
    frontier = [root_pid]
    visited: Set[int] = set()
    for _generation in range(MAX_TREE_DEPTH + 1):
        families: Set[str] = set()
        next_frontier: List[int] = []
        for pid in frontier:
            if pid in visited:
                continue
            visited.add(pid)
            row = by_pid.get(pid)
            family = _agent_family(row.command) if row is not None else None
            if family is not None:
                families.add(family)
            next_frontier.extend(child.pid for child in children.get(pid, ()))
        if families:
            return families
        frontier = next_frontier
        if not frontier:
            break
    return set()


def _nearest_family(root_pid: int, table: Sequence[ProcessRow]) -> Optional[str]:
    families = nearest_families(root_pid, table)
    return next(iter(families)) if len(families) == 1 and OTHER not in families else None


def _measure(pane_row: Mapping[str, object], read_table: Optional[TableReader]) -> Optional[str]:
    pid = pane_row.get("pid")
    if not isinstance(pid, int):
        return None
    table = read_process_table(table_reader=read_table) if read_table is not None else read_process_table()
    if table is None:
        return None
    return _nearest_family(pid, table)


async def measure(pane_row: Optional[Mapping[str, object]], read_table: Optional[TableReader] = None) -> Optional[str]:
    if not pane_row:
        return None
    try:
        return await asyncio.to_thread(_measure, pane_row, read_table)
    except (OSError, ValueError) as exc:
        logger.warning("foreground_family_unmeasured", error_type=type(exc).__name__)
        return None
