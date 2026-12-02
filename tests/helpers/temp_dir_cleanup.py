
from __future__ import annotations

import atexit
import shutil
import tempfile
import threading
from typing import Callable

_lock = threading.Lock()
_created: list[str] = []
_original: Callable[..., str] | None = None


def _tracking_mkdtemp(suffix: str | None = None, prefix: str | None = None, dir: str | None = None) -> str:
    assert _original is not None
    path = _original(suffix, prefix, dir)
    with _lock:
        _created.append(path)
    return path


def remove_tracked() -> int:
    with _lock:
        paths = list(_created)
        _created.clear()
    removed = 0
    for path in paths:
        shutil.rmtree(path, ignore_errors=True)
        removed += 1
    return removed


def install() -> None:
    global _original
    if _original is not None:
        return
    _original = tempfile.mkdtemp
    tempfile.mkdtemp = _tracking_mkdtemp  # type: ignore[assignment]
    atexit.register(remove_tracked)
