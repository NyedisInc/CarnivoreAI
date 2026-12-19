
from __future__ import annotations

import atexit
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

SESSION_PREFIX = "ccp"
_SESSION_NAME = re.compile(rf"^{SESSION_PREFIX}(\d+)(?:_[^/]+)?$")
_DARWIN_USER_TEMP = re.compile(r"^/(?:private/)?var/folders/[^/]+/[^/]+/T/?$")
_SHORT_POSIX_TMP = Path("/tmp")

_session_dir: Path | None = None
_owns_session_dir: bool = False


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _is_owned_dir(path: Path, uid: int) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == uid


def prune_stale(root: Path) -> int:
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    uid = os.getuid()
    removed = 0
    for entry in entries:
        match = _SESSION_NAME.match(entry.name)
        if not match or _pid_alive(int(match.group(1))):
            continue
        if not _is_owned_dir(entry, uid):
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    return removed


def _inherited_session_dir() -> Path | None:
    raw = os.environ.get("TMPDIR")
    if not raw:
        return None
    candidate = Path(raw)
    match = _SESSION_NAME.match(candidate.name)
    if not match:
        return None
    owner_pid = int(match.group(1))
    if owner_pid == os.getpid() or not _pid_alive(owner_pid):
        return None
    if not _is_owned_dir(candidate, os.getuid()):
        return None
    return candidate


def _choose_base_root() -> Path:
    raw_root = Path(tempfile.gettempdir())
    if _SESSION_NAME.match(raw_root.name):
        raw_root = raw_root.parent
    if _DARWIN_USER_TEMP.match(str(raw_root)) and _SHORT_POSIX_TMP.is_dir() and os.access(_SHORT_POSIX_TMP, os.W_OK):
        prune_stale(raw_root)
        return _SHORT_POSIX_TMP
    return raw_root


def remove_session_dir() -> None:
    if _session_dir is not None and _owns_session_dir:
        shutil.rmtree(_session_dir, ignore_errors=True)


def install() -> Path:
    global _session_dir, _owns_session_dir
    if _session_dir is not None:
        return _session_dir

    inherited = _inherited_session_dir()
    if inherited is not None:
        _session_dir = inherited
        _owns_session_dir = False
        tempfile.tempdir = str(_session_dir)
        return _session_dir

    root = _choose_base_root()
    prune_stale(root)
    candidate = root / f"{SESSION_PREFIX}{os.getpid()}"
    try:
        candidate.mkdir(mode=0o700)
    except FileExistsError:
        if not _is_owned_dir(candidate, os.getuid()):
            candidate = Path(tempfile.mkdtemp(prefix=f"{SESSION_PREFIX}{os.getpid()}_", dir=str(root)))
    _session_dir = candidate
    _owns_session_dir = True
    tempfile.tempdir = str(_session_dir)
    os.environ["TMPDIR"] = str(_session_dir)
    atexit.register(remove_session_dir)
    return _session_dir
