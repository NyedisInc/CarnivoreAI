
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Pattern, Tuple

from src.plugins.sdk.owner_names import OwnerNames, owner_names

GENERIC_WORDS: Tuple[str, ...] = ("owner", "the user", "the human", "the operator")


@dataclass(frozen=True)
class OwnerIdentity:

    names: OwnerNames
    pattern: Pattern[str]

    def matches(self, text: str) -> bool:
        return self.pattern.search(text or "") is not None


def build(names: OwnerNames) -> OwnerIdentity:
    first = names.name.split()[0] if names.name.split() else ""
    words = [w for w in (names.name, first, *names.aliases, *GENERIC_WORDS) if w]
    pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True)) + r")(?!\w)", re.IGNORECASE)
    return OwnerIdentity(names, pattern)


_cached: Optional[OwnerIdentity] = None


def current() -> OwnerIdentity:
    global _cached
    names = owner_names()
    if _cached is None or _cached.names != names:
        _cached = build(names)
    return _cached


def names_owner(text: str) -> bool:
    return current().matches(text)


__all__ = ["GENERIC_WORDS", "OwnerIdentity", "build", "current", "names_owner"]
