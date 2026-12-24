
from __future__ import annotations

import os
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from src.core.attention.output_holders import open_file_path
from src.core.attention.turn_counts import KIND_MONITOR
from src.core.background_work import linux_proc
from src.core.background_work.attribution import owners_from
from src.core.background_work.listing import eval_text, task_id_of
from src.core.background_work.measured import ProcessSnapshot, is_tool_shell, tree_pids
from src.core.background_work.tree import start_instant
from src.core.stuck import constants as C
from src.core.stuck.follower import child_follows
from src.core.stuck.facts import ParkedFact, ShellFact
from src.core.stuck.model import command_identity
from src.core.stuck.open_files import counting_log_paths, under_unsafe_root
from src.core.stuck.replaced_shell import is_replaced_shell
from src.core.stuck.sleep_timer import timer_window
from src.core.subagents.parent_index import parked_agent_ids, read_completion_index
from src.core.subagents.parked_launches import OpenLaunch, agent_label, command_digest, conversation_launches
from src.core.subagents.reader import agent_statuses
from src.core.timers.redact import summary as redacted_summary


@dataclass(frozen=True)
class ProcessIO:

    stdout_of: Callable[[int], Optional[str]]
    start_of: Callable[[int], Optional[datetime]]
    mtime_of: Callable[[str], Optional[datetime]]
    is_server: Callable[[int, str, List[int]], Optional[bool]] = lambda pid, command, tree: False
    alive: Callable[[int], bool] = lambda pid: True
    log_mtime_of: Callable[[str], Optional[datetime]] = lambda path: None
    written_logs_of: Callable[[int, Optional[str], Sequence[int]], List[str]] = lambda pid, task_path, peers: []


def _start_of(pid: int) -> Optional[datetime]:
    if sys.platform.startswith("linux"):
        return linux_proc.start_of(pid)
    from src.core.machine_stats import libproc_snapshot

    found = libproc_snapshot.start_text([pid])
    return start_instant(found.get(pid)) if found else None


def _mtime_of(path: str) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(os.stat(path).st_mtime, tz=timezone.utc)
    except OSError:
        return None


def _regular_file_mtime(path: str) -> Optional[datetime]:
    if under_unsafe_root(path):
        return None
    try:
        info = os.stat(path)
    except OSError:
        return None
    return datetime.fromtimestamp(info.st_mtime, tz=timezone.utc) if stat.S_ISREG(info.st_mode) else None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


DEFAULT_IO = ProcessIO(stdout_of=lambda pid: open_file_path(pid, 1), start_of=_start_of, mtime_of=_mtime_of, alive=_alive,
                       log_mtime_of=_regular_file_mtime,
                       written_logs_of=lambda pid, task_path, peers: counting_log_paths(pid, task_path=task_path, peers=peers))


@dataclass(frozen=True)
class SlowFacts:

    shells: Optional[Tuple[ShellFact, ...]]
    owner_state: Optional[Mapping[str, str]]
    parked: Optional[Tuple[ParkedFact, ...]]
    exempt_agents: FrozenSet[str]
    session_monitor: Optional[bool]


def monitor_claims(
    launches: Sequence[Tuple[OpenLaunch, bool]], *, now: datetime, process_started_at: Optional[datetime],
) -> Tuple[FrozenSet[str], bool, List[OpenLaunch]]:
    standing = [
        launch for launch, retired in launches
        if not retired and launch.kind == KIND_MONITOR and (launch.deadline is None or launch.deadline > now)
        and (process_started_at is None or launch.launched_at >= process_started_at)
    ]
    return frozenset(m.agent_id for m in standing if m.agent_id), bool(standing), standing


def _children_of(snapshot: ProcessSnapshot, pid: int) -> List[int]:
    return [k for k, parent in snapshot.parents.items() if parent == pid]


def _full_command(snapshot: ProcessSnapshot, children: Sequence[int], pid: int, *, replaced: bool = False) -> str:
    if replaced:
        return snapshot.commands.get(pid, "")
    kids = [snapshot.commands.get(k, "") for k in children]
    return eval_text(snapshot.commands.get(pid, "")) or " | ".join(k for k in kids if k) or ""


def _running_pids(pid: int, children: Sequence[int], replaced: bool) -> List[int]:
    return [pid] + list(children) if replaced else list(children)


def _command_text(full: str) -> Tuple[str, str]:
    return redacted_summary(full) or "", command_identity(full) if full.strip() else ""


def _usable_log(path: Optional[str], task_path: Optional[str]) -> bool:
    return bool(path) and path != task_path and path.startswith("/") and not path.startswith("/dev/") and not path.endswith(" (deleted)") \
        and not under_unsafe_root(path)


def _own_log_output(
    snapshot: ProcessSnapshot, running: Sequence[int], task_path: Optional[str], output_at: Optional[datetime], *, io: ProcessIO,
    claude_pid: int, shell_pid: int, now: datetime,
) -> Optional[datetime]:
    if len(running) != 1 or output_at is None:
        return output_at
    program = running[0]
    paths = [p for p in (io.stdout_of(program),) if _usable_log(p, task_path)]
    peers = [claude_pid] + [k for k, parent in snapshot.parents.items() if parent == claude_pid and k not in (shell_pid, program)]
    if program != shell_pid:
        peers.append(shell_pid)
    paths += [p for p in io.written_logs_of(program, task_path, peers) if p not in paths and _usable_log(p, task_path)]
    stamps = [min(at, now) for at in (io.log_mtime_of(p) for p in paths) if at is not None and at <= now + C.OWN_LOG_CLOCK_SLACK]
    return max([output_at] + stamps)


def read_shells(
    claude_pid: Optional[int], snapshot: Optional[ProcessSnapshot], *, io: ProcessIO,
    owner_of: Mapping[str, str], monitors: Sequence[OpenLaunch], now: Optional[datetime] = None,
) -> Optional[Tuple[ShellFact, ...]]:
    if claude_pid is None or snapshot is None or not snapshot.ok or claude_pid not in snapshot.parents:
        return None
    monitor_tasks = {m.task_id for m in monitors}
    monitor_digests = {m.command_digest for m in monitors if m.command_digest}
    found: List[ShellFact] = []
    for pid, ppid in snapshot.parents.items():
        if ppid != claude_pid or pid == claude_pid:
            continue
        path = io.stdout_of(pid)
        if not is_tool_shell(snapshot.commands.get(pid, ""), lambda path=path: path):
            continue
        task_id = task_id_of(path)
        children = _children_of(snapshot, pid)
        replaced = is_replaced_shell(snapshot.commands.get(pid, ""))
        running = _running_pids(pid, children, replaced)
        full = _full_command(snapshot, children, pid, replaced=replaced)
        text, command_hash = _command_text(full)
        evaled = eval_text(snapshot.commands.get(pid, ""))
        is_monitor = task_id in monitor_tasks or bool(evaled and command_digest(evaled) in monitor_digests)
        output_at = io.mtime_of(path) if task_id and path else None
        server = io.is_server(pid, snapshot.commands.get(pid, ""), tree_pids(snapshot, pid))
        start = io.start_of(pid)
        if server is None or start is None:
            if not io.alive(pid):
                continue
            return None
        if now is not None and output_at is not None and now - start >= C.SHELL_MIN_AGE and now - output_at >= C.SHELL_QUIET:
            output_at = _own_log_output(snapshot, running, path, output_at, io=io, claude_pid=claude_pid, shell_pid=pid, now=now)
        window = timer_window(snapshot, running, full, start_of=io.start_of)
        found.append(ShellFact(pid, start, task_id, text, output_at, owner_of.get(task_id or ""), is_monitor, server, command_hash,
                               child_follows(snapshot, running), window[0] if window else None, window[1] if window else None))
    return tuple(found)


def read_owner_state(
    transcript_path: Path, agent_ids: Sequence[str], *, process_started_at: Optional[datetime],
) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, datetime]]]:
    index = read_completion_index(transcript_path)
    if index is None:
        return None, None
    wanted = tuple(dict.fromkeys(list(agent_ids) + [a for a, end in index.by_agent_id.items() if end.parked]))
    statuses = agent_statuses(transcript_path, wanted, process_started_at=process_started_at)
    if statuses is None:
        return None, None
    parked = parked_agent_ids(index, wanted)
    states = {a: C.OWNER_PARKED if a in parked else statuses.get(a, C.OWNER_UNKNOWN) for a in wanted}
    if process_started_at is None:
        return states, None
    return states, {a: index.by_agent_id[a].at for a in parked if index.by_agent_id[a].at >= process_started_at}


def read_slow_facts(
    *, claude_pid: Optional[int], snapshot: Optional[ProcessSnapshot], transcript_path: Optional[Path],
    process_started_at: Optional[datetime], now: datetime, io: ProcessIO = DEFAULT_IO,
) -> SlowFacts:
    launches = conversation_launches(transcript_path) if transcript_path is not None else None
    if launches is None:
        return SlowFacts(None, None, None, frozenset(), None)
    exempt, any_monitor, standing = monitor_claims(launches, now=now, process_started_at=process_started_at)
    owner_of = owners_from(launches)
    shells = read_shells(claude_pid, snapshot, io=io, owner_of=owner_of, monitors=standing, now=now)
    owners = [s.owner for s in shells or () if s.owner]
    states, parked_at = read_owner_state(transcript_path, owners, process_started_at=process_started_at)
    parked: Optional[Tuple[ParkedFact, ...]] = None
    if parked_at is not None:
        parked = tuple(
            ParkedFact(a, at, agent_label(transcript_path, a), tuple(s.pid for s in shells or () if s.owner == a))
            for a, at in sorted(parked_at.items(), key=lambda kv: kv[1]))
    return SlowFacts(shells, states, parked, exempt, any_monitor)
