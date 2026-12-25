
from __future__ import annotations

import ctypes
import os
import re
import sys
from typing import Any, Dict, Optional

import structlog

logger = structlog.get_logger()

_RUSAGE_INFO_V4 = 4
_RUSAGE_WORDS = 36
_WORD_RESIDENT, _WORD_FOOTPRINT, _WORD_FOOTPRINT_PEAK = 6, 7, 28
_ARENA_LINE = re.compile(r"^(\d+) arenas \* (\d+) bytes/arena", re.MULTILINE)
_USED_LINE = re.compile(r"^# bytes in allocated blocks\s+=\s+([\d,]+)", re.MULTILINE)


class _MallocStatistics(ctypes.Structure):

    _fields_ = [("blocks_in_use", ctypes.c_uint), ("size_in_use", ctypes.c_size_t),
                ("max_size_in_use", ctypes.c_size_t), ("size_allocated", ctypes.c_size_t)]


def footprint() -> Dict[str, Optional[int]]:
    names = ("footprint_bytes", "footprint_peak_bytes", "resident_bytes")
    if sys.platform != "darwin":
        return dict.fromkeys(names)
    buffer = (ctypes.c_uint64 * (2 + _RUSAGE_WORDS))()
    if ctypes.CDLL(None).proc_pid_rusage(os.getpid(), _RUSAGE_INFO_V4, buffer) != 0:
        return dict.fromkeys(names)
    return dict(zip(names, (int(buffer[2 + word]) for word in (_WORD_FOOTPRINT, _WORD_FOOTPRINT_PEAK, _WORD_RESIDENT))))


def malloc() -> Optional[Dict[str, int]]:
    if sys.platform != "darwin":
        return None
    stats = _MallocStatistics()
    lib = ctypes.CDLL(None)
    lib.malloc_zone_statistics.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MallocStatistics)]
    lib.malloc_zone_statistics.restype = None
    lib.malloc_zone_statistics(None, ctypes.byref(stats))
    return {"in_use_bytes": stats.size_in_use, "held_bytes": stats.size_allocated, "blocks": stats.blocks_in_use}


def python_arenas() -> Dict[str, Optional[int]]:
    out: Dict[str, Optional[int]] = {"blocks": sys.getallocatedblocks(), "arenas": None, "held_bytes": None, "in_use_bytes": None}
    try:
        text = _arena_dump()
    except (AttributeError, OSError) as exc:
        logger.info("python_arena_stats_unavailable", reason=str(exc))
        return out
    arenas, used = _ARENA_LINE.search(text), _USED_LINE.search(text)
    if arenas and used:
        out.update(arenas=int(arenas[1]), held_bytes=int(arenas[1]) * int(arenas[2]), in_use_bytes=int(used[1].replace(",", "")))
    return out


def _arena_dump() -> str:
    dump = ctypes.pythonapi._PyObject_DebugMallocStats
    dump.argtypes = [ctypes.c_void_p]
    libc = ctypes.CDLL(None)
    libc.open_memstream.restype = ctypes.c_void_p
    libc.fclose.argtypes = libc.free.argtypes = [ctypes.c_void_p]
    text, size = ctypes.c_void_p(), ctypes.c_size_t()
    stream = libc.open_memstream(ctypes.byref(text), ctypes.byref(size))
    if not stream:
        raise OSError("open_memstream gave no stream")
    try:
        dump(stream)
    finally:
        libc.fclose(stream)
    try:
        return ctypes.string_at(text, size.value).decode("ascii", "replace")
    finally:
        libc.free(text)


def sqlite() -> Optional[Dict[str, int]]:
    try:
        import _sqlite3

        lib = ctypes.CDLL(_sqlite3.__file__)
        lib.sqlite3_memory_used.restype = lib.sqlite3_memory_highwater.restype = ctypes.c_int64
        return {"in_use_bytes": lib.sqlite3_memory_used(), "peak_bytes": lib.sqlite3_memory_highwater(0)}
    except (ImportError, OSError, AttributeError) as exc:
        logger.info("sqlite_memory_unavailable", reason=str(exc))
        return None
