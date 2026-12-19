
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional

from src.core.notifications import card_contract

_FRAGMENT = re.compile(r"#[A-Za-z0-9/_\-.~:%=&?@+]{1,200}")


def push_path_for(actions: Optional[Iterable[Mapping[str, Any]]]) -> Optional[str]:
    for action in actions or ():
        href = action.get("href") if isinstance(action, Mapping) else None
        if not isinstance(href, str) or not _FRAGMENT.fullmatch(href):
            continue
        path = "/" + href
        if len(path) <= card_contract.LIMITS["path"]:
            return path
    return None
