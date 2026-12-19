
from __future__ import annotations

import asyncio
import base64

import structlog
from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect
from uvicorn.protocols.utils import ClientDisconnected

from src.api.ws_repaint import capture_screen_with_geometry, paint_size_frame
from src.api.ws_startup_paint import _CLEAR_AND_HOME
from src.core import viewer_fanout
from src.core.bounded_stream import REASON_OVERFLOW
from src.core.bounded_stream import BoundedStream
from src.core.perf_hooks.monitor import PERF, frame_topic

logger = structlog.get_logger()


def _as_raw_bytes(payload: bytes | str) -> bytes:
    if isinstance(payload, bytes):
        return payload
    return base64.b64decode(payload)


_CLOSED_SOCKET_MARKERS = ("once a close message has been sent", "after sending 'websocket.close'")


def _client_gone(exc: BaseException, stream: BoundedStream) -> bool:
    if isinstance(exc, (WebSocketDisconnect, ClientDisconnected)):
        return True
    if isinstance(exc, RuntimeError) and any(m in str(exc) for m in _CLOSED_SOCKET_MARKERS):
        return True
    return stream.closed


async def _pump_text(queue: asyncio.Queue, stream: BoundedStream) -> None:
    try:
        while True:
            message = await queue.get()
            if stream.closed:
                return
            viewer_fanout.offer_text(stream, message)
    except asyncio.CancelledError:
        pass


async def _drain_viewer(
    websocket: WebSocket,
    stream: BoundedStream,
    log_monitor=None,
    session_id=None,
) -> None:
    try:
        while True:
            frame = await stream.get()
            if frame is None:
                return
            if frame.kind == viewer_fanout.FRAME_TEXT:
                await websocket.send_text(frame.payload)
                if PERF.enabled:
                    PERF.record_ws("terminal_out", frame_topic(frame.payload),
                                   len(frame.payload), stream.label)
                continue

            if frame.kind == viewer_fanout.FRAME_RESYNC:
                screen, grid, _why = await capture_screen_with_geometry(websocket, session_id)
                if screen is None:
                    stream.close(REASON_OVERFLOW)
                    continue
                await websocket.send_text(frame.payload)
                size_frame = paint_size_frame(grid)
                if size_frame is not None:
                    await websocket.send_text(size_frame)
                await websocket.send_bytes(_CLEAR_AND_HOME + screen)
                if PERF.enabled:
                    PERF.record_ws("terminal_out", frame.kind, len(screen), stream.label)
                continue

            if frame.kind == viewer_fanout.FRAME_PAINT:
                raw_bytes = _as_raw_bytes(frame.payload)
                if PERF.enabled:
                    PERF.record_ws("terminal_out", frame.kind, len(raw_bytes), stream.label)
                await websocket.send_bytes(raw_bytes)
                continue

            raw_bytes = _as_raw_bytes(frame.payload)
            if PERF.enabled:
                PERF.record_ws("terminal_out", frame.kind, len(raw_bytes), stream.label)
            await websocket.send_bytes(raw_bytes)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        if _client_gone(e, stream):
            logger.debug("drain_viewer_client_gone", error_type=type(e).__name__,
                         stream=stream.label)
        else:
            logger.error("drain_viewer_error", error=str(e), error_type=type(e).__name__)
    finally:
        stream.close()
