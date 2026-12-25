
from __future__ import annotations

import asyncio
from typing import Any, Optional

import structlog
from fastapi import APIRouter, Depends

from src.api.agent_auth import require_agent
from src.core.mcp import family_signals
from src.plugins.host.parked import RouteSlot, gate, not_loaded
from src.plugins.host.runtime import require_enabled

logger = structlog.get_logger()

FEATURE_ID = "messaging"
INSTALL_WAIT_S = 3.0

slot = RouteSlot()
_installing: Optional[asyncio.Task] = None


def _show_off() -> None:
    agent = APIRouter(dependencies=[Depends(require_agent), Depends(require_enabled(FEATURE_ID))])

    @agent.post("/sessions/{session_id}/messaging/send", include_in_schema=False)
    async def refuse(session_id: str) -> None:
        """Reached only while the feature is on and still loading. Inputs: session_id. Raises: 503."""
        raise not_loaded(FEATURE_ID)

    slot.show(gate(FEATURE_ID, "/messaging"), agent)


def _show_on() -> None:
    from src.api import messaging_agent_routes, messaging_routes  # noqa: PLC0415

    slot.show(messaging_routes.router, messaging_agent_routes.router)


async def _install(app: Any) -> None:
    from src.core.messaging import runtime  # noqa: PLC0415

    try:
        await runtime.install(app)
    except Exception as exc:  # noqa: BLE001
        logger.error("messaging_install_crashed", error_type=type(exc).__name__, exc_info=True)


async def start(app: Any) -> None:
    global _installing
    await asyncio.to_thread(__import__, "src.api.messaging_agent_routes")
    _show_on()
    family_signals.invalidate("messaging")
    database = getattr(app.state, "datastore_state", None)
    if database is not None and not database.healthy:
        logger.warning("messaging_not_started", datastore=database.status)
        return
    _installing = asyncio.create_task(_install(app))
    await asyncio.wait({_installing}, timeout=INSTALL_WAIT_S)


async def stop(app: Any) -> None:
    from src.core.messaging import runtime  # noqa: PLC0415

    _show_off()
    family_signals.invalidate("messaging")
    if _installing is not None:
        await asyncio.wait({_installing}, timeout=INSTALL_WAIT_S)
        _installing.cancel()
        await asyncio.wait({_installing})
    running, app.state.messaging = getattr(app.state, "messaging", None), None
    await runtime.uninstall(running)


from src.plugins.registry import load_all  # noqa: E402

if load_all():
    _show_on()
else:
    _show_off()
