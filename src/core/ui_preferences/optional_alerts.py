
from __future__ import annotations

from typing import Any

import structlog

logger = structlog.get_logger(__name__)

PREFERENCE_FIELD: str = "optional_alerts"


def enabled(app_state: Any) -> bool:
    store = getattr(app_state, "ui_preferences_store", None)
    if store is None:
        return False
    try:
        values = store.read().get("values")
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("optional_alerts_unreadable", error_type=type(exc).__name__)
        return False
    return isinstance(values, dict) and values.get(PREFERENCE_FIELD) is True
