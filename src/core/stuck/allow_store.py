
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import structlog

from src.core import config_writer
from src.core.stuck.allow import check_patterns
from src.core.stuck.constants import ALLOW_CONFIG_KEY

logger = structlog.get_logger(__name__)

_lock = threading.Lock()
_cache: Dict[str, Tuple[Tuple[int, int], Tuple[str, ...]]] = {}
_logged_failure: Dict[str, Tuple[Tuple[int, int], str]] = {}


def read_patterns(config_path: Path) -> Tuple[str, ...]:
    try:
        stat = os.stat(config_path)
    except OSError:
        return ()
    key = (stat.st_mtime_ns, stat.st_size)
    with _lock:
        held = _cache.get(str(config_path))
        if held is not None and held[0] == key:
            return held[1]
    try:
        data = json.loads(config_path.read_text())
        raw = data.get(ALLOW_CONFIG_KEY, []) if isinstance(data, dict) else []
        patterns = tuple(p for p in raw if isinstance(p, str)) if isinstance(raw, list) else ()
    except (OSError, ValueError) as exc:
        failure = (key, type(exc).__name__)
        with _lock:
            first = _logged_failure.get(str(config_path)) != failure
            _logged_failure[str(config_path)] = failure
        if first:
            logger.warning("stuck_allow_unreadable", error_type=failure[1])
        return ()
    with _lock:
        _cache[str(config_path)] = (key, patterns)
        _logged_failure.pop(str(config_path), None)
    return patterns


def write_patterns(config_path: Path, patterns: Sequence[str]) -> List[str]:
    kept = check_patterns(patterns)
    if not config_path.exists():
        raise FileNotFoundError(f"config file not found: {config_path}")

    def merge(data: dict) -> Optional[dict]:
        data[ALLOW_CONFIG_KEY] = kept
        return data

    config_writer.commit(config_path, merge)
    return kept


def config_path() -> Path:
    from src.config import settings

    return Path(settings.auth_config_file).expanduser()


def configured_patterns() -> Tuple[str, ...]:
    return read_patterns(config_path())
