
from __future__ import annotations

from typing import List, Optional

from src.core.ui_preferences.constants import OWNER_ALIASES_MAX_COUNT, OWNER_DISPLAY_NAME_MAX


class OwnerAliasesError(ValueError):
    pass


def check_owner_aliases(value: Optional[List[str]]) -> Optional[List[str]]:
    if value is None:
        return None
    if len(value) > OWNER_ALIASES_MAX_COUNT:
        raise OwnerAliasesError(f"owner_aliases holds at most {OWNER_ALIASES_MAX_COUNT} names")
    kept: List[str] = []
    for raw in value:
        alias = raw.strip()
        if not alias or len(alias) > OWNER_DISPLAY_NAME_MAX or any(not ch.isprintable() for ch in alias):
            raise OwnerAliasesError(f"each owner_aliases entry must be 1 to {OWNER_DISPLAY_NAME_MAX} printable characters")
        if alias.lower() not in {k.lower() for k in kept}:
            kept.append(alias)
    return kept
