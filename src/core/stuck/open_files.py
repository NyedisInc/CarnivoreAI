
from __future__ import annotations

import ctypes
import functools
import os
import re
import stat
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

import structlog

from src.core.attention.output_holders import (
    _LIBPROC, _PROC_PIDFDVNODEPATHINFO, _Unmeasurable, _VnodeFdInfoWithPath, _vnode_fds, libproc_available,
)
from src.core.stuck import constants as C

logger = structlog.get_logger(__name__)

_O_ACCMODE, _O_WRONLY, _O_RDWR = 0o3, 0o1, 0o2
_FWRITE = 0x2
_FDINFO_FLAGS = re.compile(r"^flags:\s*([0-7]+)\s*$", re.M)
_DB_MAGIC_HEADS: Tuple[bytes, ...] = (b"SQLite format 3\x00", b"\x37\x7f\x06\x82", b"\x37\x7f\x06\x83", b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7")
_MAGIC_BYTES = 16


@dataclass(frozen=True)
class OpenFile:

    fd: int
    path: str
    dev: int
    ino: int
    writable: bool
    regular: bool


def under_mount_root(path: str) -> bool:
    return any(path == root or path.startswith(root + "/") for root in C.OWN_LOG_SKIP_ROOTS)


@functools.lru_cache(maxsize=1)
def _cloud_roots() -> Tuple[str, ...]:
    homes = {os.path.expanduser("~"), os.path.realpath(os.path.expanduser("~"))}
    return tuple(sorted(home + marker for home in homes for marker in C.OWN_LOG_CLOUD_MARKERS))


def under_cloud_path(path: str) -> bool:
    padded = path + "/"
    return any(marker + "/" in padded for marker in C.OWN_LOG_CLOUD_MARKERS) or any(path == root or path.startswith(root + "/") for root in _cloud_roots())


def under_unsafe_root(path: str) -> bool:
    return under_mount_root(path) or under_cloud_path(path)


def parse_fdinfo_flags(text: str) -> Optional[int]:
    match = _FDINFO_FLAGS.search(text or "")
    return int(match.group(1), 8) if match else None


def linux_flags_writable(flags: int) -> bool:
    return flags & _O_ACCMODE in (_O_WRONLY, _O_RDWR)


def _read_libproc(pid: int, cap: int) -> Optional[List[OpenFile]]:
    try:
        fds = _vnode_fds(pid)
    except _Unmeasurable as exc:
        logger.debug("stuck_open_files_unreadable", pid=pid, error=str(exc))
        return None
    if fds is None:
        return None
    found: List[OpenFile] = []
    info = _VnodeFdInfoWithPath()
    for fd in sorted(fds)[:cap]:
        size = _LIBPROC.proc_pidfdinfo(pid, fd, _PROC_PIDFDVNODEPATHINFO, ctypes.byref(info), ctypes.sizeof(info))
        if size < ctypes.sizeof(info):
            continue
        vstat = info.pvip.vip_vi.vi_stat
        path = info.pvip.vip_path.decode("utf-8", errors="replace")
        found.append(OpenFile(fd, path, int(vstat.vst_dev), int(vstat.vst_ino), bool(info.pfi.fi_openflags & _FWRITE),
                              stat.S_IFMT(vstat.vst_mode) == stat.S_IFREG))
    return found


def _procfs_file(pid: int, name: str) -> Optional[OpenFile]:
    base = "/proc/%d" % pid
    try:
        path = os.readlink("%s/fd/%s" % (base, name))
    except OSError:
        return None
    if not path.startswith("/"):
        return None
    if under_unsafe_root(path):
        return OpenFile(int(name), path, 0, 0, False, False)
    try:
        with open("%s/fdinfo/%s" % (base, name), "r", encoding="ascii", errors="replace") as handle:
            flags = parse_fdinfo_flags(handle.read())
        info = os.stat("%s/fd/%s" % (base, name))
    except OSError:
        return None
    return OpenFile(int(name), path, info.st_dev, info.st_ino, flags is not None and linux_flags_writable(flags), stat.S_ISREG(info.st_mode))


def _read_procfs(pid: int, cap: int) -> Optional[List[OpenFile]]:
    try:
        names = sorted((n for n in os.listdir("/proc/%d/fd" % pid) if n.isdigit()), key=int)[:cap]
    except OSError:
        return None
    return [f for f in (_procfs_file(pid, n) for n in names) if f is not None]


def read_open_files(pid: int, *, cap: int) -> Optional[List[OpenFile]]:
    if libproc_available():
        return _read_libproc(pid, cap)
    if os.path.isdir("/proc/self/fd"):
        return _read_procfs(pid, cap)
    return None


def is_excluded_name(name: str) -> bool:
    lowered = name.lower()
    return lowered in C.OWN_LOG_EXCLUDED_NAMES or lowered.endswith(C.OWN_LOG_EXCLUDED_SUFFIXES)


def is_candidate_path(path: str) -> bool:
    if not path.startswith("/") or path.startswith("/dev/") or path.endswith(" (deleted)") or under_unsafe_root(path):
        return False
    if C.OWN_LOG_SHARED_MARKER in path:
        return False
    return not any(path == root or path.startswith(root + "/") for root in C.OWN_LOG_SHARED_ROOTS)


def looks_like_database(path: str) -> bool:
    if under_unsafe_root(path):
        return True
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return True
    try:
        head = os.read(fd, _MAGIC_BYTES)
    except OSError:
        return True
    finally:
        os.close(fd)
    return any(head.startswith(magic) for magic in _DB_MAGIC_HEADS)


def _written_by_others(peers: Sequence[int]) -> Set[Tuple[int, int]]:
    held: Set[Tuple[int, int]] = set()
    for peer in peers:
        for item in read_open_files(peer, cap=C.OWN_LOG_PEER_MAX_DESCRIPTORS) or ():
            if item.writable and item.regular:
                held.add((item.dev, item.ino))
    return held


def _is_task_file(path: str, task_path: Optional[str]) -> bool:
    if not task_path:
        return False
    return path == task_path or (path.endswith(".output") and os.path.dirname(path) == os.path.dirname(task_path))


def counting_log_paths(pid: int, *, task_path: Optional[str], peers: Sequence[int]) -> List[str]:
    if len(peers) > C.OWN_LOG_MAX_PEERS:
        return []
    held: Dict[Tuple[int, int], OpenFile] = {}
    for item in read_open_files(pid, cap=C.OWN_LOG_MAX_DESCRIPTORS) or ():
        if (item.writable and item.regular and is_candidate_path(item.path) and not _is_task_file(item.path, task_path)
                and not is_excluded_name(os.path.basename(item.path))):
            held.setdefault((item.dev, item.ino), item)
    held = {key: item for key, item in held.items() if not looks_like_database(item.path)}
    if held and peers:
        for key in _written_by_others(peers):
            held.pop(key, None)
    return [item.path for item in held.values()]
