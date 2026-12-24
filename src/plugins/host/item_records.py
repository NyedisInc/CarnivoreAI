
from __future__ import annotations

from typing import Any, Dict, Sequence, Tuple

from src.plugins.host.ui_doc import UiDocError

ITEM_RECORDS_SLOT = "taskmanager.item_records"
MAX_ITEM_RECORDS = 200
TONES = ("waiting", "running", "ok", "failed", "none")
TITLE_MAX = 120
STATE_MAX = 40
LABEL_MAX = 40
_FIELDS = frozenset({"item_id", "title", "state", "tone", "at"})


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    words = " ".join(c for c in value.split() if c.isprintable())
    return words if 0 < len(words) <= limit else ""


def validate_label_entry(raw_items: Sequence[Any], *, path: str) -> Tuple[Dict[str, Any], ...]:
    if len(raw_items) != 1 or not isinstance(raw_items[0], dict) or set(raw_items[0]) != {"label"} or not _text(raw_items[0]["label"], LABEL_MAX):
        raise UiDocError("bad_slot_entry", path)
    return ()


def validate_item_records(raw_items: Sequence[Any], *, path: str) -> Tuple[Dict[str, Any], ...]:
    if len(raw_items) > MAX_ITEM_RECORDS:
        raise UiDocError("too_many_items", path)
    out = []
    for idx, item in enumerate(raw_items):
        where = f"{path}/{idx}"
        if not isinstance(item, dict):
            raise UiDocError("bad_slot_entry", where)
        extra = set(item) - _FIELDS
        if extra:
            raise UiDocError("unknown_field", f"{where}/{sorted(map(str, extra))[0][:30]}")
        item_id = item.get("item_id")
        if isinstance(item_id, bool) or not isinstance(item_id, int) or item_id < 1:
            raise UiDocError("bad_item_id", f"{where}/item_id")
        title, state = _text(item.get("title"), TITLE_MAX), _text(item.get("state"), STATE_MAX)
        if not title:
            raise UiDocError("bad_title", f"{where}/title")
        if not state:
            raise UiDocError("bad_state", f"{where}/state")
        if item.get("tone") not in TONES:
            raise UiDocError("bad_tone", f"{where}/tone")
        record: Dict[str, Any] = {"item_id": item_id, "title": title, "state": state, "tone": item["tone"]}
        if "at" in item:
            at = item["at"]
            if isinstance(at, bool) or not isinstance(at, (int, float)) or at < 0:
                raise UiDocError("bad_at", f"{where}/at")
            record["at"] = float(at)
        out.append(record)
    return tuple(out)
