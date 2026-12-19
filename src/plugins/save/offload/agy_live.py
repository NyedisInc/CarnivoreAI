
from __future__ import annotations

import fcntl
import json
import os
import subprocess
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

import structlog

from src.plugins.save.offload import constants as C
from src.plugins.sdk import vault_agy

logger = structlog.get_logger()

LSOF_TIMEOUT_SECONDS: float = 15.0
LsofRunner = Callable[[Sequence[str]], Tuple[int, str]]


def _run_lsof(paths: Sequence[str]) -> Tuple[int, str]:
    done = subprocess.run(["lsof", "-t", "--", *paths], capture_output=True, text=True, timeout=LSOF_TIMEOUT_SECONDS, check=False)
    return done.returncode, done.stdout


def _store_files(conversation_id: str, home: Path) -> List[Path]:
    db = Path(home) / "conversations" / f"{conversation_id}.db"
    return [db, Path(str(db) + "-wal"), Path(str(db) + "-shm"), Path(str(db) + "-journal"), Path(home) / "presence" / f"{conversation_id}.lock"]


def holders(conversation_id: str, home: Path, lsof: Optional[LsofRunner] = None) -> Optional[List[int]]:
    existing = [str(p) for p in _store_files(conversation_id, home) if os.path.lexists(p)]
    if not existing:
        return []
    try:
        code, out = (lsof or _run_lsof)(existing)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("agy_lsof_unavailable", error_type=type(exc).__name__, error=str(exc)[:200])
        return None
    if code not in (0, 1):
        logger.warning("agy_lsof_failed", returncode=code)
        return None
    pids = [int(line) for line in out.split() if line.isdigit()]
    return [p for p in pids if p != os.getpid()]


def open_holders(paths: Sequence[Path], lsof: Optional[LsofRunner] = None) -> Optional[List[int]]:
    existing = [str(p) for p in paths if os.path.lexists(p)]
    if not existing:
        return []
    try:
        code, out = (lsof or _run_lsof)(existing)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("agy_lsof_unavailable", error_type=type(exc).__name__, error=str(exc)[:200])
        return None
    if code not in (0, 1):
        logger.warning("agy_lsof_failed", returncode=code)
        return None
    return [p for p in (int(line) for line in out.split() if line.isdigit()) if p != os.getpid()]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def bridge_holds(conversation_id: str, state_dir: Path) -> bool:
    folder = vault_agy.state_folder(state_dir)
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    for name in names:
        stem, _, suffix = name.rpartition(".")
        if suffix != "json" or not stem.isdigit() or not _alive(int(stem)):
            continue
        try:
            data = json.loads((folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("conversation_id") == conversation_id:
            return True
    return False


def presence_locked(conversation_id: str, home: Path) -> bool:
    path = Path(home) / "presence" / f"{conversation_id}.lock"
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError as exc:
            logger.warning("agy_presence_lock_unreadable", error=str(exc)[:200])
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def database_state(conversation_id: str, home: Path) -> Optional[str]:
    db = Path(home) / "conversations" / f"{conversation_id}.db"
    if os.path.lexists(str(db) + "-journal"):
        return C.REASON_DB_OPEN
    try:
        return C.REASON_DB_OPEN if os.lstat(str(db) + "-wal").st_size > 0 else None
    except FileNotFoundError:
        return None
    except OSError:
        return C.REASON_DB_OPEN


def reasons(conversation_id: str, home: Path, state_dir: Path, lsof: Optional[LsofRunner] = None) -> Tuple[str, ...]:
    found: List[str] = []
    seen = holders(conversation_id, home, lsof)
    if seen is None:
        found.append(C.REASON_AGY_UNCHECKED)
    if seen or bridge_holds(conversation_id, state_dir) or presence_locked(conversation_id, home):
        found.append(C.REASON_AGY_LIVE)
    state = database_state(conversation_id, home)
    if state is not None:
        found.append(state)
    return tuple(r for r in C.REASONS if r in found)
