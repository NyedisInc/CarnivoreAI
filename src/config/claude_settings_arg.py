
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SETTINGS_FLAG = "--settings"


class MergeConflict(Exception):
    pass


def find(args: List[str]) -> Optional[Tuple[int, int, str, bool]]:
    for i, a in enumerate(args):
        if a == SETTINGS_FLAG and i + 1 < len(args):
            return i, i + 1, args[i + 1], False
        if a.startswith(SETTINGS_FLAG + "="):
            return i, i, a[len(SETTINGS_FLAG) + 1:], True
    return None


def load(value: str) -> Optional[Dict[str, Any]]:
    try:
        text = value if value.lstrip().startswith("{") else Path(value).expanduser().read_text(encoding="utf-8")
        doc = json.loads(text)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _combine(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        out = dict(base)
        for key, value in patch.items():
            out[key] = _combine(base[key], value) if key in base else value
        return out
    if isinstance(base, list) and isinstance(patch, list):
        return [*base, *patch]
    if base == patch:
        return base
    raise MergeConflict


def merge(args: List[str], patch: Dict[str, Any]) -> Optional[List[str]]:
    theirs = find(args)
    doc: Dict[str, Any] = {}
    if theirs is not None:
        loaded = load(theirs[2])
        if loaded is None:
            return None
        doc = loaded
    try:
        merged = _combine(doc, patch)
        text = json.dumps(merged, separators=(",", ":"))
        if json.loads(text) != merged:
            return None
    except (MergeConflict, TypeError, ValueError):
        return None
    if theirs is None:
        return [*args, SETTINGS_FLAG, text]
    _flag_i, val_i, _value, joined = theirs
    out = list(args)
    out[val_i] = f"{SETTINGS_FLAG}={text}" if joined else text
    return out
