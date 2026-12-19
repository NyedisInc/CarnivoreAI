
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, FrozenSet, List, Optional, Set, Tuple

import structlog

logger = structlog.get_logger()

ACCOUNTS_MULTIPLE: str = "multiple"
ACCOUNTS_SINGLE: str = "single"
ACCOUNTS_UNKNOWN: str = "unknown"

_OWNER_RECORDS: Tuple[Tuple[bytes, str], ...] = (
    (b'{"type":"session-owner"', "accountUuid"),
    (b'{"type":"bridge-session"', "ownerAccountUuid"),
)
FORK_SCAN_LINES: int = 400
MAX_FORK_DEPTH: int = 3
_FORKED_FROM = re.compile(rb'"forkedFrom":\{"sessionId":"([0-9A-Za-z_-]{1,64})"')

LocateFn = Callable[[str], Optional[Path]]


@dataclass(frozen=True)
class TranscriptScan:

    owners: FrozenSet[str]
    origins: Tuple[str, ...]
    readable: bool


def _owner_of(line: bytes) -> Optional[str]:
    for prefix, key in _OWNER_RECORDS:
        if line.startswith(prefix):
            try:
                value = json.loads(line).get(key)
            except (ValueError, AttributeError):
                return None
            return value if isinstance(value, str) and value else None
    return None


def scan_transcript(path: Path) -> TranscriptScan:
    owners: Set[str] = set()
    origins: List[str] = []
    try:
        with open(path, "rb") as handle:
            for number, line in enumerate(handle):
                owner = _owner_of(line)
                if owner is not None:
                    owners.add(owner)
                if number < FORK_SCAN_LINES and b'"forkedFrom"' in line:
                    match = _FORKED_FROM.search(line)
                    if match is not None and match.group(1).decode("ascii") not in origins:
                        origins.append(match.group(1).decode("ascii"))
    except OSError as exc:
        logger.warning("transcript_accounts_unreadable", path=str(path), error=str(exc))
        return TranscriptScan(frozenset(), (), False)
    return TranscriptScan(frozenset(owners), tuple(origins), True)


def collect_owners(path: Path, locate: LocateFn, *, depth: int = 0, seen: Optional[Set[str]] = None) -> Optional[FrozenSet[str]]:
    visited = seen if seen is not None else set()
    visited.add(path.stem)
    scan = scan_transcript(path)
    if not scan.readable:
        return None
    owners = set(scan.owners)
    for origin in scan.origins:
        if len(owners) > 1:
            break
        if origin in visited:
            continue
        origin_path = locate(origin) if depth < MAX_FORK_DEPTH else None
        origin_owners = collect_owners(origin_path, locate, depth=depth + 1, seen=visited) if origin_path else None
        if origin_owners is None:
            return frozenset(owners) if len(owners) > 1 else None
        owners |= origin_owners
    return frozenset(owners)


def accounts_verdict(path: Optional[Path], locate: LocateFn) -> str:
    if path is None:
        return ACCOUNTS_UNKNOWN
    owners = collect_owners(path, locate)
    if not owners:
        return ACCOUNTS_UNKNOWN
    return ACCOUNTS_MULTIPLE if len(owners) > 1 else ACCOUNTS_SINGLE
