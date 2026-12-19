
from __future__ import annotations

from typing import Any, Dict, Sequence, Tuple

from src.plugins.host.ui_doc import UiDocError

MENU_BADGE_SLOT = "menu.badge"
MAX_MENU_BADGE_ITEMS = 1
MAX_MENU_BADGE_COUNT = 999_999


def validate_menu_badge_items(raw_items: Sequence[Any], *, path: str) -> Tuple[Dict[str, Any], ...]:
    if len(raw_items) > MAX_MENU_BADGE_ITEMS:
        raise UiDocError("too_many_items", path)
    out: Tuple[Dict[str, Any], ...] = ()
    for idx, item in enumerate(raw_items):
        where = f"{path}/{idx}"
        if not isinstance(item, dict):
            raise UiDocError("bad_slot_entry", where)
        extra = set(item) - {"count"}
        if extra:
            raise UiDocError("unknown_field", f"{where}/{sorted(map(str, extra))[0][:30]}")
        count = item.get("count")
        if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= MAX_MENU_BADGE_COUNT:
            raise UiDocError("bad_count", f"{where}/count")
        if count > 0:
            out = ({"count": count},)
    return out
