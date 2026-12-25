
from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import stat
from pathlib import Path
from typing import Annotated, Any, Dict, FrozenSet, Iterator, Optional, Tuple, TypeAliasType, get_origin

import structlog
import uvicorn
from fastapi.params import Depends

from src.core.federation.peer_http import PEER_KEEP_ALIVE_SECONDS

logger = structlog.get_logger()

SOCKET_NAME_PREFIX = "peer-"


class PeerLinkTag:

    def __init__(self, app: Any, public: Optional[FrozenSet[str]] = None) -> None:
        self.app = app
        self._public = public
        self._allowed: Optional[list] = None

    def _permits(self, scope: Any) -> bool:
        from src.api import mesh_dark

        if mesh_dark.hidden(scope):
            return False
        if self._allowed is None:
            self._allowed = peer_allowed_routes(self.app, self._public)
        return any(rx.match(scope["path"]) for rx in self._allowed)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            scope["via_peer_link"] = True
            if not self._permits(scope):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 4404})
                else:
                    await send({"type": "http.response.start", "status": 404, "headers": []})
                    await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)


class _NoSignalServer(uvicorn.Server):

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def socket_path_for(directory: Path, instance_tag: str) -> str:
    return str(directory / f"{SOCKET_NAME_PREFIX}{instance_tag}.sock")


class PeerListener:

    def __init__(self, app: Any, path: str) -> None:
        self.path = path
        self._server = _NoSignalServer(uvicorn.Config(
            PeerLinkTag(app), uds=path, lifespan="off", log_level="warning", access_log=False,
            proxy_headers=False, ws="websockets", timeout_keep_alive=PEER_KEEP_ALIVE_SECONDS,
            log_config=None))
        self._task: Optional["asyncio.Task[None]"] = None

    async def start(self, timeout: float = 5.0) -> None:
        directory = Path(self.path).parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        with contextlib.suppress(FileNotFoundError):
            if stat.S_ISSOCK(os.lstat(self.path).st_mode):
                os.unlink(self.path)
        self._task = asyncio.create_task(self._server.serve(), name="peer-listener")
        deadline = asyncio.get_running_loop().time() + timeout
        while not self._server.started:
            if self._task.done() or asyncio.get_running_loop().time() > deadline:
                raise RuntimeError("the peer-link listener did not start")
            await asyncio.sleep(0.02)
        os.chmod(self.path, 0o600)
        logger.info("peer_listener_started")

    async def stop(self) -> None:
        self._server.should_exit = True
        if self._task is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._task, timeout=5)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.path)


def _may_take_peer(call: Any, known: Dict[Any, bool]) -> bool:
    if hasattr(call, "peer_scope"):
        return True
    if call not in known:
        known[call] = False
        try:
            params = inspect.signature(call, eval_str=True).parameters.values()
        except Exception:
            known[call] = True
            return True
        marks = [m for p in params for m in (p.default, *(p.annotation.__metadata__ if get_origin(p.annotation) is Annotated else ()))]
        known[call] = any(isinstance(p.annotation, TypeAliasType) for p in params) or any(
            m.dependency is None or _may_take_peer(m.dependency, known) for m in marks if isinstance(m, Depends))
    return known[call]


def peer_allowed_routes(app: Any, public: Optional[FrozenSet[str]] = None) -> list:
    from fastapi.routing import APIRoute, APIWebSocketRoute
    from starlette.routing import compile_path

    known: Dict[Any, bool] = {}

    def calls(dependant: Any) -> Iterator[Any]:
        yield dependant.call
        for sub in dependant.dependencies:
            yield from calls(sub)

    def walk(routes: Any, prefix: str = "") -> Iterator[Tuple[str, Any]]:
        for route in routes:
            if isinstance(route, (APIRoute, APIWebSocketRoute)):
                yield prefix + route.path, route
            elif hasattr(route, "original_router"):
                yield from walk(route.original_router.routes, prefix + (route.include_context.prefix or ""))
            elif hasattr(route, "routes"):
                yield from walk(route.routes, prefix)

    def takes_peer(path: str, route: Any) -> bool:
        try:
            return (any(_may_take_peer(call, known) for call in (route.endpoint, *(d.dependency for d in route.dependencies)))
                    and any(hasattr(c, "peer_scope") for c in calls(route.dependant)))
        except Exception as exc:
            logger.error("peer_route_unreadable", path=path, error=f"{type(exc).__name__}: {exc}")
            return False

    open_paths = public if public is not None else {"/api/v1/federation/token", "/api/v1/federation/prove"}
    return [compile_path(path)[0] for path, r in walk(app.routes) if path in open_paths or takes_peer(path, r)]
