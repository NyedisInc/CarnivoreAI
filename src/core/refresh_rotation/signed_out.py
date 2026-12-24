
from __future__ import annotations

import asyncio
import weakref
from typing import Any, Iterable, Optional, Set

import structlog
from starlette.websockets import WebSocketDisconnect

logger = structlog.get_logger()

CLOSE_CODE = 4401

_dead: Set[str] = set()
_sockets: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()
_closing: Set["asyncio.Task[None]"] = set()


def is_dead(family: Optional[str]) -> bool:
    return family in _dead


def watch(websocket: Any, family: Optional[str]) -> None:
    if not family:
        return
    receive = websocket._receive

    async def guarded() -> Any:
        message = await receive()
        return {"type": "websocket.disconnect", "code": CLOSE_CODE} if family in _dead else message

    websocket._receive = guarded
    _sockets[websocket] = family


def mark(families: Iterable[str]) -> None:
    _dead.update(families)
    for websocket in [ws for ws, family in list(_sockets.items()) if family in _dead]:
        _sockets.pop(websocket, None)
        task = asyncio.get_running_loop().create_task(_close(websocket))
        _closing.add(task)
        task.add_done_callback(_closing.discard)


async def _close(websocket: Any) -> None:
    try:
        await websocket.close(code=CLOSE_CODE, reason="signed out")
    except (RuntimeError, OSError, WebSocketDisconnect) as exc:
        logger.info("signed_out_socket_close_skipped", error_type=type(exc).__name__)
