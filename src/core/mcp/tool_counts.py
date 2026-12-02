
from __future__ import annotations

import json
from typing import Iterable, Mapping

CHARS_PER_TOKEN = 4


def tool_tokens(definition: Mapping[str, object]) -> int:
    chars = sum(len(str(definition.get(key) or "")) for key in ("name", "description"))
    chars += len(json.dumps(definition.get("inputSchema") or {}, separators=(",", ":")))
    return max(1, -(-chars // CHARS_PER_TOKEN))


def group_counts(rows: Iterable[Mapping[str, object]]) -> dict[str, int]:
    listed = list(rows)
    return {"on": sum(1 for row in listed if row["enabled"]), "total": len(listed)}


def totals(rows: Iterable[Mapping[str, object]]) -> dict[str, object]:
    listed = list(rows)
    return {
        "registered": len(listed),
        "on": sum(1 for row in listed if row["enabled"]),
        "tokens": sum(int(row["tokens"]) for row in listed if row["enabled"] and not row["family_hidden"]),
        "tokens_approximate": True,
    }
