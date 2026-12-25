
from __future__ import annotations

import gzip
import hashlib
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import structlog

from src.core.safe_io.atomic_write import atomic_write_bytes

logger = structlog.get_logger()

GZIP_LEVEL = 6

DISK_MIN_BYTES = 64 * 1024
_CHECK_STEP = 16 * 1024


@dataclass(frozen=True)
class _Entry:

    mtime: float
    size: int
    gzip_bytes: bytes


_cache: dict[str, _Entry] = {}
_lock = threading.Lock()

_disk_dir: Optional[Path] = None
_disk_used: set[str] = set()


def keep_on_disk(folder: Optional[Path]) -> None:
    global _disk_dir
    _disk_dir = folder
    _disk_used.clear()


def _unpacks_to(kept: bytes, raw: bytes) -> bool:
    unpack, done = zlib.decompressobj(wbits=31), 0
    for start in range(0, len(kept), _CHECK_STEP):
        piece = unpack.decompress(kept[start : start + _CHECK_STEP], len(raw) - done + 1)
        if raw[done : done + len(piece)] != piece:
            return False
        done += len(piece)
    return done == len(raw) and unpack.eof and not unpack.unused_data


def compress(raw: bytes) -> bytes:
    if _disk_dir is None or len(raw) < DISK_MIN_BYTES:
        return gzip.compress(raw, compresslevel=GZIP_LEVEL)
    path = _disk_dir / f"{hashlib.sha256(raw).hexdigest()}-{GZIP_LEVEL}.gz"
    _disk_used.add(path.name)
    try:
        kept = path.read_bytes()
        if _unpacks_to(kept, raw):
            return kept
    except (OSError, zlib.error):
        pass
    made = gzip.compress(raw, compresslevel=GZIP_LEVEL)
    try:
        atomic_write_bytes(path, made, mode=0o600, parent_mode=0o700)
    except OSError as exc:
        logger.warning("static_gzip_not_kept", error=str(exc))
    return made


def drop_unused_on_disk() -> int:
    gone = 0
    for path in _disk_dir.glob("*.gz") if _disk_dir is not None else ():
        if path.name not in _disk_used:
            try:
                path.unlink()
                gone += 1
            except OSError as exc:
                logger.warning("static_gzip_not_dropped", error=str(exc))
    return gone


def peek(cache_key: str, mtime: float, size: int) -> Optional[bytes]:
    with _lock:
        entry = _cache.get(cache_key)
    if entry is not None and entry.mtime == mtime and entry.size == size:
        return entry.gzip_bytes
    return None


def compress_and_cache(
    cache_key: str, mtime: float, size: int, get_raw_bytes: Callable[[], bytes]
) -> bytes:
    raw = get_raw_bytes()
    compressed = compress(raw)
    with _lock:
        _cache[cache_key] = _Entry(mtime=mtime, size=size, gzip_bytes=compressed)
    return compressed


def gzip_cached(
    cache_key: str, mtime: float, size: int, get_raw_bytes: Callable[[], bytes]
) -> bytes:
    cached = peek(cache_key, mtime, size)
    if cached is not None:
        return cached
    return compress_and_cache(cache_key, mtime, size, get_raw_bytes)


def warm(entries: list[tuple[str, float, int, Callable[[], bytes]]]) -> int:
    count = 0
    for cache_key, mtime, size, get_raw_bytes in entries:
        gzip_cached(cache_key, mtime, size, get_raw_bytes)
        count += 1
    return count


def cache_size() -> int:
    with _lock:
        return len(_cache)
