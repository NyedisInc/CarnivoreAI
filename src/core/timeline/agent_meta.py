
from __future__ import annotations

import errno
import json
import os
import threading
import time
from collections import OrderedDict
from typing import Dict, Optional, Tuple

import structlog

from src.core.timeline.model import SAFE_AGENT_ID

log = structlog.get_logger(__name__)

META_SUFFIX = ".meta.json"
JSONL_SUFFIX = ".jsonl"
MAX_META_BYTES = 64 * 1024
MISSING_SETTLED_SECONDS = 60.0
MAX_REMEMBERED = 8192
_READ_ERRORS = (OSError, ValueError)

_REMEMBERED: "OrderedDict[str, Optional[str]]" = OrderedDict()
_INDEXES: "OrderedDict[tuple, Dict[str, str]]" = OrderedDict()
MAX_INDEXES = 64
_LOCK = threading.Lock()


def meta_path(agent_file: str) -> str:
    base = agent_file[: -len(JSONL_SUFFIX)] if agent_file.endswith(JSONL_SUFFIX) else agent_file
    return base + META_SUFFIX


def _read_tool_use_id(path: str) -> Optional[str]:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None
        raise
    with os.fdopen(descriptor, "rb") as handle:
        data = handle.read(MAX_META_BYTES)
    document = json.loads(data)
    found = document.get("toolUseId") if isinstance(document, dict) else None
    return found if isinstance(found, str) else None


def _resolve(agent_file: str) -> Tuple[Optional[str], bool]:
    path = meta_path(agent_file)
    with _LOCK:
        if path in _REMEMBERED:
            return _REMEMBERED[path], True
    try:
        found = _read_tool_use_id(path)
    except FileNotFoundError:
        try:
            settled = time.time() - os.stat(agent_file).st_mtime > MISSING_SETTLED_SECONDS
        except OSError:
            settled = False
        found, remember = None, settled
    except _READ_ERRORS as exc:
        log.debug("timeline_agent_meta_unreadable", error=type(exc).__name__)
        return None, False
    else:
        remember = True
    if remember:
        with _LOCK:
            _REMEMBERED[path] = found
            while len(_REMEMBERED) > MAX_REMEMBERED:
                _REMEMBERED.popitem(last=False)
    return found, remember


def _build_index(listing: Dict[str, str]) -> Tuple[Dict[str, str], bool]:
    index: Dict[str, str] = {}
    complete = True
    for agent_id, real in listing.items():
        if not SAFE_AGENT_ID.fullmatch(agent_id):
            continue
        found, final = _resolve(real)
        complete = complete and final
        if found is not None:
            index.setdefault(found, agent_id)
    return index, complete


def agent_id_for_call(listing: Dict[str, str], tool_use_id: str) -> Optional[str]:
    key = getattr(listing, "key", None)
    if key is not None:
        with _LOCK:
            held = _INDEXES.get(key)
            if held is not None:
                _INDEXES.move_to_end(key)
        if held is not None:
            return held.get(tool_use_id)
    index, complete = _build_index(listing)
    if key is not None and complete:
        with _LOCK:
            _INDEXES[key] = index
            while len(_INDEXES) > MAX_INDEXES:
                _INDEXES.popitem(last=False)
    return index.get(tool_use_id)


def forget() -> None:
    with _LOCK:
        _REMEMBERED.clear()
        _INDEXES.clear()
