
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from src.plugins.save.vault.digest import _clip

_TS = re.compile(rb'"created_at"\s*:\s*"([^"]+)"')
_USER = b'"USER_INPUT"'
_SCAN_LINES = 8
_REQUEST = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)


def prompt_text(content: Any) -> Optional[str]:
    if not isinstance(content, str):
        return None
    found = _REQUEST.search(content)
    return (found.group(1) if found else content).strip() or None


def chunk_digest(raw: bytes) -> Dict[str, Any]:
    lines: List[bytes] = raw.split(b"\n")
    if lines and not lines[-1]:
        lines.pop()
    out: Dict[str, Any] = {"n": len(lines), "t": 0, "c": 0, "a": _edge_ts_with(lines[:_SCAN_LINES]), "z": _edge_ts_with(lines[::-1][:_SCAN_LINES]),
                           "f": None, "l": None}
    for line in lines:
        if _USER not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        text = prompt_text(rec.get("content")) if isinstance(rec, dict) and rec.get("type") == "USER_INPUT" else None
        if text:
            out["t"] += 1
            out["f"] = out["f"] if out["f"] is not None else _clip(text)
            out["l"] = _clip(text)
    return out


def _edge_ts_with(lines: List[bytes]) -> Optional[str]:
    for line in lines:
        match = _TS.search(line)
        if match:
            return match.group(1).decode("utf-8", "replace")
    return None
