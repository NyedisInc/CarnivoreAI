
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, Iterable, List, Optional

PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"
VERDICTS = (PASS, FAIL, UNKNOWN)

CHECK_VAULT = "vault"
CHECK_SEARCH = "search"
CHECK_LISTING = "listing"
CHECK_MIRROR = "mirror"
CHECK_RESTORE = "restore"
CHECK_DATABASE = "database"
CHECK_SEARCH_INDEX = "search_index"
CHECK_MERGE = "merge"

INSTALL = "*"


class UnknownVerdict(ValueError):
    pass


@dataclass(frozen=True)
class Line:

    conversation_id: str
    check: str
    status: str
    reason: str = ""

    def as_json(self) -> Dict[str, str]:
        return asdict(self)


def line(conversation_id: str, check: str, status: str, reason: str = "") -> Line:
    if status not in VERDICTS:
        raise UnknownVerdict(f"unknown verdict {status!r}")
    return Line(conversation_id, check, status, reason[:300])


def totals(lines: Iterable[Line]) -> Dict[str, Dict[str, int]]:
    counted: Dict[str, Dict[str, int]] = {}
    for item in lines:
        counted.setdefault(item.check, {v: 0 for v in VERDICTS})[item.status] += 1
    return counted


def overall(lines: List[Line]) -> str:
    statuses = {item.status for item in lines}
    if FAIL in statuses:
        return FAIL
    return UNKNOWN if (UNKNOWN in statuses or not any(item.conversation_id != INSTALL for item in lines)) else PASS


def first_reason(reasons: List[str]) -> Optional[str]:
    if not reasons:
        return None
    return reasons[0] + (f" (+{len(reasons) - 1} more)" if len(reasons) > 1 else "")
