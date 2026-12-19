
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from src.core.codex_helpers import constants as K

_Identifier = Tuple[int, int, str]


def is_exact_version(text: object) -> bool:
    return isinstance(text, str) and re.fullmatch(K.EXACT_VERSION_PATTERN, text) is not None


def _order(text: str) -> Optional[Tuple[List[int], int, List[_Identifier]]]:
    if not is_exact_version(text):
        return None
    numbers, _dash, prerelease = text.partition("-")
    identifiers = [(0, int(part), "") if part.isdecimal() else (1, 0, part) for part in prerelease.split(".")] if prerelease else []
    return [int(part) for part in numbers.split(".")], 0 if prerelease else 1, identifiers


def is_newer(latest: str, installed: str) -> bool:
    a, b = _order(latest), _order(installed)
    return a > b if a is not None and b is not None else latest != installed
