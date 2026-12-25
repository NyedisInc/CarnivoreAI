
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

import structlog

from src.core.safe_file_write import write_private_file

logger = structlog.get_logger()

FILE_MODE = 0o600


@dataclass(frozen=True)
class SavedCopy:

    hello: Dict[str, Any]
    lists: Mapping[str, Optional[bytes]]


def _path(folder: Path, name: str) -> Path:
    return folder / f"copy-{hashlib.sha256(name.encode('utf-8')).hexdigest()[:16]}.jsonl"


def load(folder: Path, name: str, digest: str) -> Optional[SavedCopy]:
    try:
        first, *rest = _path(folder, name).read_bytes().splitlines()
        head = json.loads(first)
        if head["made_from"] != digest or not isinstance(head["hello"], dict):
            return None
        lists = {method.decode("ascii"): text or None for method, _, text in (line.partition(b"\t") for line in rest)}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("shared_helper_saved_copy_unreadable", helper=name, error=type(exc).__name__)
        return None
    return SavedCopy(head["hello"], lists)


def store(folder: Path, name: str, digest: str, copy: SavedCopy) -> None:
    lines = [json.dumps({"made_from": digest, "hello": copy.hello}).encode("ascii"),
             *(method.encode("ascii") + b"\t" + (text or b"") for method, text in copy.lists.items())]
    try:
        write_private_file(folder, _path(folder, name).name, b"\n".join(lines) + b"\n", FILE_MODE)
    except OSError as exc:
        logger.warning("shared_helper_saved_copy_failed", helper=name, error=type(exc).__name__)
