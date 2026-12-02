
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Tuple

import structlog

from src.core.owner_identity import identity

logger = structlog.get_logger()

NAME_FIELD, ALIASES_FIELD = "owner_display_name", "owner_aliases"


@dataclass(frozen=True)
class OwnerNames:

    name: str = ""
    aliases: Tuple[str, ...] = ()


_read_preferences: Optional[Callable[[], Mapping[str, Any]]] = None
_last: OwnerNames = OwnerNames()


def install(read_preferences: Callable[[], Mapping[str, Any]]) -> None:
    global _read_preferences
    _read_preferences = read_preferences


def uninstall() -> None:
    global _read_preferences, _last
    _read_preferences = None
    _last = OwnerNames()


def owner_names() -> OwnerNames:
    global _last
    stored: Mapping[str, Any] = {}
    if _read_preferences is not None:
        try:
            values = _read_preferences().get("values")
        except (OSError, ValueError) as exc:
            logger.error("owner_names_unreadable", error_type=type(exc).__name__, error=str(exc)[:300])
            return _last
        stored = values if isinstance(values, Mapping) else {}
    name = stored.get(NAME_FIELD)
    aliases = stored.get(ALIASES_FIELD)
    _last = OwnerNames(
        name=str(name).strip() if isinstance(name, str) and name.strip() else (identity.os_account_full_name() or ""),
        aliases=tuple(str(a) for a in aliases if isinstance(a, str) and a.strip()) if isinstance(aliases, list) else (),
    )
    return _last


__all__ = ["ALIASES_FIELD", "NAME_FIELD", "OwnerNames", "install", "owner_names", "uninstall"]
