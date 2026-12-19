
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional, Tuple

import structlog

from src.api.attach_settle import read_pane_geometry
from src.api.ws_connections import _resolve_backend
from src.api.ws_startup_paint import _CLEAR_AND_HOME
from src.core import viewer_fanout
from src.core.bounded_stream import OFFER_ACCEPTED
from src.models import WSMessageType

logger = structlog.get_logger()


def paint_size_frame(grid: Optional[Tuple[int, int]]) -> Optional[str]:
    if not grid or grid[0] <= 0 or grid[1] <= 0:
        return None
    return json.dumps({
        "type": WSMessageType.TERMINAL_SIZE,
        "cols": grid[0],
        "rows": grid[1],
        "measured": True,
        "paint_follows": True,
    })


async def capture_screen_with_geometry(
    websocket: Any, session_id: Optional[str]
) -> tuple[Optional[bytes], Optional[Tuple[int, int]], str]:
    services = getattr(websocket.app.state, "services", None)
    registry = getattr(services, "registry", None)
    backend = _resolve_backend(registry, session_id) if registry is not None else None
    if backend is None:
        logger.info("ws_repaint_no_backend", session_id=session_id)
        return None, None, "no_backend"
    grid: Optional[Tuple[int, int]] = None
    try:
        combined = getattr(backend, "capture_visible_screen_with_geometry", None)
        if callable(combined):
            screen, grid = await asyncio.to_thread(combined)
        else:
            screen = await asyncio.to_thread(backend.capture_visible_screen)
            grid = await read_pane_geometry(backend)
    except (OSError, RuntimeError, ValueError) as exc:
        logger.warning("ws_repaint_capture_failed", session_id=session_id, error=str(exc))
        return None, None, "capture_failed"
    if not screen:
        return None, None, "nothing"
    return screen, grid, "ok"


async def capture_screen(websocket: Any, session_id: Optional[str]) -> tuple[Optional[bytes], str]:
    screen, _grid, why = await capture_screen_with_geometry(websocket, session_id)
    return screen, why


async def repaint(websocket: Any, session_id: Optional[str], stream: Any) -> str:
    if not viewer_fanout.is_viewer_stream(stream):
        return "no_stream"
    screen, grid, why = await capture_screen_with_geometry(websocket, session_id)
    if screen is None:
        return why
    size_frame = paint_size_frame(grid)
    if size_frame is not None:
        viewer_fanout.offer_text(stream, size_frame)
    outcome = viewer_fanout.offer_paint(stream, _CLEAR_AND_HOME + screen)
    logger.debug("ws_repaint", session_id=session_id, size=len(screen), outcome=outcome)
    return "queued" if outcome == OFFER_ACCEPTED else outcome


RESUME_CAPTURE_ATTEMPTS = 3


async def resume(websocket: Any, session_id: Optional[str], stream: Any) -> str:
    if not viewer_fanout.is_viewer_stream(stream):
        return "no_stream"
    why = "stale"
    try:
        for _ in range(RESUME_CAPTURE_ATTEMPTS):
            held = getattr(stream, "held_chunks", 0)
            screen, grid, why = await capture_screen_with_geometry(websocket, session_id)
            if why == "no_backend":
                break
            if screen is not None and getattr(stream, "held_chunks", 0) == held:
                size_frame = paint_size_frame(grid)
                if size_frame is not None:
                    viewer_fanout.offer_text(stream, size_frame)
                outcome = viewer_fanout.offer_paint(stream, _CLEAR_AND_HOME + screen)
                return "queued" if outcome == OFFER_ACCEPTED else outcome
    finally:
        stream.paused = False
    fallback = getattr(stream, "resync_now", None)
    if fallback is None:
        return why
    logger.info("ws_resume_resync", session_id=session_id, why=why)
    fallback()
    return "resync"
