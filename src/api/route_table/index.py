
from __future__ import annotations

from operator import attrgetter, is_, itemgetter
from typing import Any, Callable, Dict, List, Optional, Tuple

import fastapi
import fastapi.routing as fastapi_routing
import structlog
from fastapi.routing import APIRoute, APIRouter
from starlette.routing import BaseRoute, Match, Mount, Route, WebSocketRoute, compile_path
from starlette.types import Receive, Scope, Send

logger = structlog.get_logger()

_version = attrgetter("_routes_version")
_order = itemgetter(0)


def _alone(route: BaseRoute) -> APIRouter:
    router = APIRouter()
    router.routes.append(route)
    return router


class _Entry:

    __slots__ = ("context", "holder", "path", "pattern", "plain", "route", "server")

    def __init__(self, route: BaseRoute, context: Any) -> None:
        self.route = route
        self.context = context
        self.path: Optional[str] = (context.prefix if context else "") + route.path if isinstance(route, (Route, WebSocketRoute, Mount)) else None
        self.plain = isinstance(route, APIRoute) and type(route).matches is APIRoute.matches
        self.pattern: Optional[Callable[[str], Any]] = None
        self.holder: Optional[BaseRoute] = None
        self.server: Optional[APIRouter] = None

    def hold(self) -> BaseRoute:
        if self.holder is None:
            self.holder = self.route if self.context is None else fastapi_routing._IncludedRouter(original_router=_alone(self.route), include_context=self.context)
        return self.holder

    def takes(self, scope: Scope, path: str) -> bool:
        if not self.plain:
            return self.hold().matches(scope)[0] == Match.FULL
        if scope["type"] != "http" or (self.route.methods and scope["method"] not in self.route.methods):
            return False
        if self.pattern is None:
            self.pattern = compile_path(self.path)[0].match
        return self.pattern(path) is not None

    async def serve(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.server is None:
            self.server = _alone(self.hold())
        await self.server.app(scope, receive, send)


class RouteIndex:

    def __init__(self, router: APIRouter) -> None:
        self._router = router
        self._scan = router.middleware_stack
        self._off = False
        self._top: List[BaseRoute] = []
        self._routers: List[APIRouter] = []
        self._changes = -1
        self._fixed: Dict[str, List[Tuple[int, _Entry]]] = {}
        self._below: Dict[Optional[str], List[Tuple[int, _Entry]]] = {}

    def _changed(self) -> bool:
        top = self._router.routes
        return len(top) != len(self._top) or not all(map(is_, top, self._top)) or sum(map(_version, self._routers)) != self._changes

    def _make(self) -> None:
        top, routers, fixed, below = list(self._router.routes), {id(self._router): self._router}, {}, {}
        changes = _version(self._router)
        count = 0

        def walk(routes: List[BaseRoute], context: Any) -> None:
            nonlocal changes, count
            for route in routes:
                if isinstance(route, fastapi_routing._IncludedRouter):
                    inner = route.original_router
                    if id(inner) not in routers:
                        routers[id(inner)] = inner
                        changes += _version(inner)
                    walk(inner.routes, route.include_context if context is None else context.combine(route.include_context))
                    continue
                entry = _Entry(route, context)
                if entry.path is None:
                    place = below.setdefault(None, [])
                elif "{" in entry.path:
                    place = below.setdefault(entry.path[:entry.path.index("{")].rpartition("/")[0], [])
                elif isinstance(route, Mount):
                    place = below.setdefault(entry.path.rstrip("/"), [])
                else:
                    place = fixed.setdefault(entry.path, [])
                place.append((count, entry))
                count += 1

        walk(top, None)
        self._top, self._routers, self._changes, self._fixed, self._below = top, list(routers.values()), changes, fixed, below

    def find(self, scope: Scope) -> Optional[_Entry]:
        if self._changed():
            self._make()
        path = fastapi_routing.get_route_path(scope)
        if path.endswith("\n"):
            return None
        filed = [self._below.get(None), self._fixed.get(path)]
        cut = path.find("/")
        while cut >= 0:
            filed.append(self._below.get(path[:cut]))
            cut = path.find("/", cut + 1)
        near = [entries for entries in filed if entries]
        for _, entry in near[0] if len(near) == 1 else sorted((e for entries in near for e in entries), key=_order):
            if entry.takes(scope, path):
                return entry
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        entry = None
        if not self._off and scope["type"] in ("http", "websocket"):
            try:
                entry = self.find(scope)
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                self._off = True
                logger.warning("route_index_off", reason=f"{type(exc).__name__}: {exc}", fastapi=fastapi.__version__)
        if entry is None:
            await self._scan(scope, receive, send)
            return
        scope.setdefault("router", self._router)
        await entry.serve(scope, receive, send)


def install(app: Any) -> bool:
    router = app.router
    index = RouteIndex(router)
    try:
        if router.middleware_stack != router.app:
            raise TypeError("the router has middleware of its own")
        index._make()
    except (AttributeError, TypeError, ValueError) as exc:
        logger.warning("route_index_off", reason=f"{type(exc).__name__}: {exc}", fastapi=fastapi.__version__)
        return False
    router.middleware_stack = index
    return True
