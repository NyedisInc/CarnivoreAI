
from __future__ import annotations

import re
from typing import Dict, List, Optional

from src.core.ui_preferences.constants import (
    DEVICE_ID_PATTERN,
    DEVICE_NAME_MAX,
    DEVICE_NAMES_MAX_COUNT,
    OWNER_ALIASES_MAX_COUNT,
    OWNER_DISPLAY_NAME_MAX,
)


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


_DEVICE_ID = re.compile(DEVICE_ID_PATTERN)


class DeviceNamesError(ValueError):
    pass


def check_device_names(value: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
    if value is None:
        return None
    if len(value) > DEVICE_NAMES_MAX_COUNT:
        raise DeviceNamesError(f"device_names holds at most {DEVICE_NAMES_MAX_COUNT} devices")
    kept: Dict[str, str] = {}
    for device_id, raw in value.items():
        name = raw.strip()
        if not _DEVICE_ID.match(device_id):
            raise DeviceNamesError("device_names is keyed by device ids")
        if not name or len(name) > DEVICE_NAME_MAX or any(not ch.isprintable() for ch in name):
            raise DeviceNamesError(f"each device name must be 1 to {DEVICE_NAME_MAX} printable characters")
        kept[device_id] = name
    return kept
