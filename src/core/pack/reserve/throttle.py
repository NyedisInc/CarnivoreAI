
from __future__ import annotations

import os
import sqlite3
import sys
import threading
import time
from contextlib import closing
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Set, Tuple

import structlog

from src.core.machine_stats import cpu_busy, libproc_snapshot
from src.core.pack.load import process_tree
from src.core.tmux_transport.run import tmux_argv_stdout
from src.core.tmux_discovery import TmuxVersionSkewError, tmux_argv_prefix

logger = structlog.get_logger()

PRIO_DARWIN_PROCESS = 4
PRIO_DARWIN_BG = 0x1000
TICK_SECONDS = 10.0
CLEAR_AFTER_SECONDS = 60.0
CLEAR_MARGIN = 0.05
HOLD_SECONDS = 30.0
BURN_PCT = 10.0

SetPriority = Callable[[int, int, int], None]
Select = Callable[[List[process_tree.Proc]], Optional[Tuple[Set[int], Set[int]]]]
StartOf = Callable[[Iterable[int]], Optional[Dict[int, str]]]
Viewing = Callable[[Set[str]], Set[str]]
_AGENT_SESSIONS_SQL = ("SELECT s.tmux_socket, s.tmux_name FROM swarm_agents a JOIN sessions s ON s.id = a.session_row_id "
                       "JOIN swarm_wakes w ON w.agent_id = a.id AND w.ended_at IS NULL "
                       "WHERE a.torn_down_at IS NULL AND s.tmux_name IS NOT NULL AND s.origin != 'peer' "
                       "UNION SELECT s.tmux_socket, s.tmux_name FROM swarm_remote_bodies b JOIN sessions s ON s.id = b.session_row_id "
                       "WHERE b.torn_down_at IS NULL AND s.tmux_name IS NOT NULL AND s.origin != 'peer'")


ArgvOf = Callable[[Set[int]], Optional[Mapping[int, Tuple[str, ...]]]]


def _real_argv(pids: Set[int]) -> Optional[Dict[int, Tuple[str, ...]]]:
    details = libproc_snapshot.process_details(pids) if pids else {}
    return None if details is None else {p: d.argv for p, d in details.items()}


def set_background(pid: int, on: bool, *, setpriority: Optional[SetPriority] = None) -> bool:
    call = setpriority or os.setpriority
    try:
        call(PRIO_DARWIN_PROCESS, pid, PRIO_DARWIN_BG if on else 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False
    except OSError as exc:
        logger.info("pack_throttle_setpriority_failed", pid=pid, error=type(exc).__name__)
        return False


def agent_panes(open_db: Callable[[], sqlite3.Connection], *, run: Optional[Callable[[List[str]], Optional[str]]] = None,
                viewing: Optional[Viewing] = None) -> Tuple[List[int], List[int]]:
    with closing(open_db()) as conn:
        wanted: Dict[str, Set[str]] = {}
        for socket, name in conn.execute(_AGENT_SESSIONS_SQL):
            wanted.setdefault(str(socket), set()).add(str(name))
    reader = run or tmux_argv_stdout
    seen: List[Tuple[str, int, bool]] = []
    for socket, names in wanted.items():
        try:
            argv = tmux_argv_prefix(socket)
        except TmuxVersionSkewError:
            continue
        out = reader(argv + ["list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{session_attached}"])
        for line in (out or "").splitlines():
            parts = line.split("\t")
            if len(parts) == 3 and parts[0] in names and parts[1].isdigit():
                seen.append((parts[0], int(parts[1]), parts[2] != "0"))
    watched = viewing({name for name, _, _ in seen}) if viewing is not None and seen else set()
    loose = [pid for name, pid, client in seen if not client and name not in watched]
    held = [pid for name, pid, client in seen if client or name in watched]
    return loose, held


def _burning(proc: process_tree.Proc) -> bool:
    return proc.running is not None and proc.cpu >= BURN_PCT


def _cooled(proc: process_tree.Proc) -> bool:
    return proc.running == 0 and proc.cpu < BURN_PCT


def _pick(rows: Iterable[process_tree.Proc], excess: float) -> List[process_tree.Proc]:
    out: List[process_tree.Proc] = []
    for proc in sorted(filter(_burning, rows), key=lambda p: p.cpu, reverse=True):
        if excess <= 0:
            break
        out.append(proc)
        excess -= proc.cpu / 100
    return out


class Throttle:

    def __init__(self, *, measure: Callable[[], Optional[Tuple[float, float, int]]], roots: Callable[[], List[int]],
                 ps: Callable[[], Optional[List[process_tree.Proc]]] = process_tree.read, setpriority: Optional[SetPriority] = None,
                 clock: Callable[[], float] = time.monotonic, enabled: Optional[bool] = None, select: Optional[Select] = None,
                 exempt: Optional[Callable[[], List[int]]] = None, start_of: StartOf = libproc_snapshot.start_text,
                 argv_of: ArgvOf = _real_argv, meter: Optional[cpu_busy.CpuMeter] = None) -> None:
        self._measure, self._roots, self._ps, self._set, self._clock, self._select = measure, roots, ps, setpriority, clock, select
        self._exempt, self._start_of, self._argv_of, self._meter = exempt, start_of, argv_of, meter or cpu_busy.CpuMeter()
        self.enabled = sys.platform == "darwin" if enabled is None else enabled
        self._lock = threading.RLock()
        self.throttled: Set[int] = set()
        self.parked_cores = 0.0
        self._started: Dict[int, str] = {}
        self._normal: Set[int] = set()
        self._since: Dict[int, float] = {}
        self._free: Dict[int, Tuple[Optional[str], float]] = {}
        self._again = False
        self._under_since: Optional[float] = None

    def held_pids(self) -> FrozenSet[int]:
        with self._lock:
            return frozenset(self.throttled)

    def _agent_pids(self) -> Optional[Tuple[Dict[int, process_tree.Proc], Set[int]]]:
        procs = self._ps()
        if procs is None:
            return None
        me = os.getpid()
        if self._select is not None:
            picked = self._select(procs)
            if picked is None:
                return None
            may, scope = picked
        else:
            roots = [r for r in self._roots() if r != me]
            held = [r for r in (self._exempt() if self._exempt is not None else []) if r != me]
            found = process_tree.trees(procs, roots + held)
            scope = set().union(*found.values())
            argv = self._argv_of(set().union(*(found[r] for r in roots if r in found)) - {me})
            if argv is None:
                return None
            from src.core.pack.reserve.session_demote import is_agent_argv
            may = set()
            for root in roots:
                tree = found.get(root, set())
                agents = {p for p in tree if is_agent_argv(argv.get(p, ()))}
                below = set().union(*process_tree.trees(procs, agents).values()) if agents else tree
                may |= below - agents - {root}
        return {p.pid: p for p in procs if p.pid in may and p.pid != me}, scope - {me}

    def _starts(self, pids: Iterable[int]) -> Dict[int, str]:
        return self._start_of(pids) or {}

    def _resting(self, now: float) -> Set[int]:
        self._free = {p: spell for p, spell in self._free.items() if spell[1] > now}
        starts = self._starts(self._free) if self._free else {}
        return {p for p, (start, _) in self._free.items() if start in (None, starts.get(p))}

    def _restore_strays(self, scope: Set[int]) -> None:
        gone = self.throttled - scope
        now = self._starts(gone) if gone else {}
        for pid in gone:
            if self._started.get(pid) is not None and now.get(pid) == self._started[pid]:
                set_background(pid, False, setpriority=self._set)

    def tick(self, covered: float = 0.0) -> int:
        self.parked_cores = 0.0
        if not self.enabled:
            return 0
        figures, share = self._measure(), self._meter.busy_fraction(cpu_busy.FAST_WINDOW_S)
        over = figures is not None and figures[0] > figures[1]
        picked = self._agent_pids() if over or (figures is not None and (self.throttled or self._again)) else None
        if figures is None or picked is None:
            return len(self.throttled)
        (busy, line, cores), (may, scope), now = figures, picked, self._clock()
        if busy >= line - CLEAR_MARGIN * cores:
            self._under_since = None
        elif self._under_since is None:
            self._under_since = now
        rested = self._under_since is not None and now - self._under_since >= CLEAR_AFTER_SECONDS
        spent = {p for p in self.throttled if now - self._since.get(p, now) >= HOLD_SECONDS}
        self._free.update({p: (self._started.get(p), now + (now - self._since[p])) for p in spent})
        resting = self._resting(now)
        keep = set() if rested else {p for p in self.throttled - spent if p in may and not _cooled(may[p])}
        busy_now = busy if share is None else share * cores
        fresh = _pick((row for p, row in may.items() if p not in keep and p not in resting), busy_now - line - covered) if over else []
        starts = self._starts([p.pid for p in fresh]) if fresh else {}
        for pid in scope - keep - self._normal - {p.pid for p in fresh}:
            set_background(pid, False, setpriority=self._set)
        self._restore_strays(scope)
        self._again = bool(self.throttled)
        with self._lock:
            self.throttled = keep | {p.pid for p in fresh}
        self._started = {p: t for p, t in {**self._started, **starts}.items() if p in self.throttled}
        self._since = {p: self._since.get(p, now) for p in self.throttled}
        for proc in fresh:
            if set_background(proc.pid, True, setpriority=self._set):
                self.parked_cores += proc.cpu / 100
            else:
                with self._lock:
                    self.throttled.discard(proc.pid)
        self._normal = scope - self.throttled
        return len(self.throttled)

    def boot_clear(self) -> int:
        self._again = True
        picked = self._agent_pids() if self.enabled else None
        if picked is None:
            return 0
        self._normal = set(picked[1])
        return sum(1 for pid in picked[1] if set_background(pid, False, setpriority=self._set))


def measure_local(wired: Any, *, default_busy_fraction: Optional[float] = None) -> Optional[Tuple[float, float, int]]:
    from src.core.pack.reserve import local

    cores = os.cpu_count()
    busy = cpu_busy.METER.busy_cores(cores)["busy_1"]
    if busy is None:
        try:
            busy, _, _ = os.getloadavg()
        except OSError:
            return None
    active = local.active_reserve(wired)
    if not cores or (active is None and default_busy_fraction is None):
        return None
    line = cores * default_busy_fraction if active is None else cores * (1 - active["cpu_pct"] / 100)
    return min(busy, float(cores)), line, cores
