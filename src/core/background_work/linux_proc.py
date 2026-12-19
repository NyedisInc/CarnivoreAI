
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Set

from src.core.conversation_writers import MeasureError

PROC_ROOT: Path = Path("/proc")

_STARTTIME_INDEX: int = 22 - 3

_STATE_LISTEN: str = "0A"

_TCP_TABLES = ("net/tcp", "net/tcp6")


def _boot_time(proc_root: Path) -> Optional[int]:
    try:
        for line in (proc_root / "stat").read_text().splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def start_of(pid: int, *, proc_root: Path = PROC_ROOT, clock_ticks: Optional[int] = None) -> Optional[datetime]:
    ticks = clock_ticks or os.sysconf("SC_CLK_TCK")
    boot = _boot_time(proc_root)
    try:
        text = (proc_root / str(pid) / "stat").read_text()
        fields = text[text.rindex(")") + 2:].split()
        started = int(fields[_STARTTIME_INDEX])
    except (OSError, ValueError, IndexError):
        return None
    if boot is None or ticks <= 0:
        return None
    return datetime.fromtimestamp(boot + started // ticks, tz=timezone.utc)


def _listening_inodes(proc_root: Path) -> Set[int]:
    found: Set[int] = set()
    read_any = False
    for table in _TCP_TABLES:
        try:
            lines = (proc_root / table).read_text().splitlines()[1:]
        except OSError:
            continue
        read_any = True
        for line in lines:
            cols = line.split()
            if len(cols) > 9 and cols[3] == _STATE_LISTEN and cols[9].isdigit():
                found.add(int(cols[9]))
    if not read_any:
        raise MeasureError("no readable /proc/net/tcp table")
    return found


def pid_holds_listener(pid: int, *, proc_root: Path = PROC_ROOT) -> bool:
    listening = _listening_inodes(proc_root)
    fd_dir = proc_root / str(pid) / "fd"
    try:
        entries = list(fd_dir.iterdir())
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise MeasureError("cannot read the fds of pid %d: %s" % (pid, exc)) from exc
    for entry in entries:
        try:
            target = os.readlink(entry)
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]") and target[8:-1].isdigit() and int(target[8:-1]) in listening:
            return True
    return False
