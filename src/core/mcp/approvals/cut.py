
from __future__ import annotations

import json
import unicodedata
from typing import Any, List


def no_breaks(text: str) -> str:
    kinds = ((c, unicodedata.category(c)) for c in text)
    return "".join(" " if kind in ("Cc", "Zl", "Zp") else json.dumps(c)[1:-1] if kind == "Cf" else c for c, kind in kinds)


def cut(value: Any, limit: int = 80, quote: str = "") -> str:
    text = no_breaks(str(value))
    over = len(text) - limit
    return f"{quote}{text}{quote}" if over <= 0 else f"({over} more characters not shown) {quote}{text[:limit]}...{quote}"


def listed(values: List[str], room: int = 360, each: int = 160) -> str:
    shown = [cut(value, each) for value in values]
    kept = 1
    while kept < len(shown) and len("; ".join(shown[:kept + 1])) <= room:
        kept += 1
    left = len(shown) - kept
    return (f"({left} more not shown) " if left > 0 else "") + ("; ".join(shown[:kept]) or "none")
