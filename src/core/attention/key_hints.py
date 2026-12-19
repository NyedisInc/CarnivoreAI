
from __future__ import annotations

import re
from typing import Pattern

HINT_FLAGS: int = re.I


def hint_regex(pattern: str, flags: int = 0) -> Pattern[str]:
    return re.compile(pattern, flags | HINT_FLAGS)
