
from __future__ import annotations

import asyncio
from typing import Any, Mapping

import structlog

from src.core.provider_setup.installers import INSTALLERS

logger = structlog.get_logger(__name__)


async def type_install_command(session_id: str, sidecars: Any, backends: Mapping[str, Any], *, attempts: int, delay_seconds: float) -> str:
    kind = sidecars.take_pending_install(session_id)
    installer = INSTALLERS.get(kind) if kind else None
    backend = backends.get(session_id)
    if installer is None or backend is None:
        return "none"
    payload = (installer.command() + "\n").encode("utf-8")
    for _attempt in range(attempts):
        try:
            await backend.write(payload)
            logger.info("cli_install_command_typed", session_id=session_id, kind=kind)
            return "issued"
        except (OSError, RuntimeError, ValueError):
            await asyncio.sleep(delay_seconds)
    logger.warning("cli_install_command_type_failed", session_id=session_id, kind=kind)
    return "failed"
