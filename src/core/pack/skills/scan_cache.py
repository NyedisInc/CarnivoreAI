
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Dict, List, Optional

import structlog

from src.core import message_model_secret_guards, message_model_secret_redaction, message_model_secrets, secret_scan, secret_scanning

logger = structlog.get_logger()

MAX_ENTRIES = 20_000
FILE_NAME = "skills-scan-clean.json"


def detector_files() -> List[Path]:
    modules = (message_model_secrets, message_model_secret_guards, message_model_secret_redaction, secret_scan)
    paths = [Path(m.__file__) for m in modules]
    paths += sorted(Path(secret_scanning.__file__).parent.glob("*.py"))
    return [*paths, Path(__file__).with_name("secrets_gate.py")]


def _detector_version() -> Optional[str]:
    digest = hashlib.sha256(sys.version.encode())
    try:
        for path in detector_files():
            data = path.read_bytes()
            digest.update(f"\0{path.name}\0{len(data)}\0".encode() + data)
    except OSError as exc:
        logger.warning("pack_skills_scan_version_unreadable", errno=exc.errno)
        return None
    return digest.hexdigest()


VERSION: Optional[str] = _detector_version()

_lock = threading.Lock()
_path: Optional[Path] = None
_clean: Dict[str, None] = {}
_dirty = False


def configure(folder: Optional[Path]) -> None:
    global _path, _dirty
    with _lock:
        _clean.clear()
        _dirty = False
        _path = Path(folder) / FILE_NAME if folder is not None and VERSION is not None else None
        if _path is None:
            return
        try:
            stored = json.loads(_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            logger.warning("pack_skills_scan_cache_unreadable", error_type=type(exc).__name__)
            return
        if isinstance(stored, dict) and stored.get("v") == VERSION and isinstance(stored.get("clean"), list):
            _clean.update(dict.fromkeys(k for k in stored["clean"] if isinstance(k, str)))


def is_clean(digest: str) -> bool:
    with _lock:
        if _path is None or digest not in _clean:
            return False
        _clean[digest] = _clean.pop(digest)
        return True


def mark_clean(digest: str) -> None:
    global _dirty
    with _lock:
        if _path is not None:
            _clean[digest] = None
            _dirty = True
            while len(_clean) > MAX_ENTRIES:
                del _clean[next(iter(_clean))]


def save() -> None:
    global _dirty
    with _lock:
        if _path is None or not _dirty:
            return
        try:
            _path.parent.mkdir(parents=True, exist_ok=True)
            handle, temp = tempfile.mkstemp(dir=_path.parent, prefix=FILE_NAME, suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump({"v": VERSION, "clean": list(_clean)}, out)
            os.replace(temp, _path)
            _dirty = False
        except OSError as exc:
            logger.warning("pack_skills_scan_cache_unsaved", errno=exc.errno)
