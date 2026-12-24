
from __future__ import annotations

from typing import Any

import structlog

from src.plugins.sdk import ports
from src.core.session_roles.read import PORT

logger = structlog.get_logger()
_PORT_ERRORS = (OSError, RuntimeError, ValueError, LookupError, AttributeError, PermissionError)


async def after_change(app_state: Any) -> None:
    port = ports.get(PORT)
    if port is None:
        return
    try:
        await port.check_gone(app_state)
    except _PORT_ERRORS as exc:
        logger.warning("session_roles.check.failed", error=type(exc).__name__)


async def after_archive(app_state: Any, session_uuid: str, heirs: list) -> None:
    from src.core.session_roles import archive_guard

    await archive_guard.hand_over(app_state, session_uuid, heirs)
    await after_change(app_state)
