
from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Iterable, List, Sequence

from src.core.stuck.constants import MAX_ALLOW_PATTERN_CHARS, MAX_ALLOW_PATTERNS


class AllowListError(ValueError):
    pass


def matches_allow(text: str, patterns: Iterable[str]) -> bool:
    haystack = (text or "").lower()
    if not haystack:
        return False
    return any(fnmatchcase(haystack, "*" + p.lower().strip("*") + "*") for p in patterns if p)


def check_patterns(value: Sequence[str]) -> List[str]:
    if len(value) > MAX_ALLOW_PATTERNS:
        raise AllowListError(f"at most {MAX_ALLOW_PATTERNS} patterns")
    kept: List[str] = []
    for raw in value:
        pattern = raw.strip()
        if not pattern or len(pattern) > MAX_ALLOW_PATTERN_CHARS or any(not ch.isprintable() for ch in pattern):
            raise AllowListError(f"each pattern is 1 to {MAX_ALLOW_PATTERN_CHARS} printable characters")
        if pattern.lower() not in {k.lower() for k in kept}:
            kept.append(pattern)
    return kept
