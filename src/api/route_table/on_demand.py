"""Build a route when it is first used, not twice at every start.

FastAPI builds each route's dependency tree and its body and response checkers when the route is declared, and builds all of it a second
time for the router it was included in; only that second copy answers. Of about 1,500 routes some 170 are ever called. After
:func:`install` a declared route holds what finding and naming it needs, and everything else is made by FASTAPI'S OWN constructor the first
time anything reads it, so no value and no check can differ from an eager build, and a build that fails raises: a route is never served
without its checks. The price is that a wrongly declared route is found at its first call; ``tests/python/route_table`` builds all of them.
"""

from __future__ import annotations

import dataclasses
import inspect
from typing import Any, Callable, Dict, FrozenSet

import fastapi
import fastapi.routing as fastapi_routing
import structlog
from fastapi.routing import APIRoute
from starlette.routing import compile_path, get_name

logger = structlog.get_logger()

_PENDING = "_carnivore_pending"
_PATH_FIELDS = ("path_regex", "path_format", "param_convertors")
_ROUTE_FIELDS = ("path", "endpoint", "name", "methods", "dependencies")
_CONTEXT_FIELDS = ("original_route", "starlette_route", "frontend_prefix", "path", "endpoint", "name", "methods")


class Unsupported(Exception):
    pass


def _fill(target: Any, name: str) -> Any:
    held = target.__dict__
    if name in _PATH_FIELDS and "path" in held:
        for field, value in zip(_PATH_FIELDS, compile_path(held["path"])):
            held.setdefault(field, value)
        return held[name]
    build = held.get(_PENDING)
    if build is not None:
        for field, value in build(target).items():
            held.setdefault(field, value)
        held.pop(_PENDING, None)
    if name not in held:
        raise AttributeError(f"{type(target).__name__!r} object has no attribute {name!r}")
    return held[name]


def _route_missing(route: APIRoute, name: str) -> Any:
    if name.startswith("__"):
        raise AttributeError(name)
    return _fill(route, name)


def _declare_route(original: Callable[..., None]) -> Callable[..., None]:

    def __init__(self: APIRoute, path: str, endpoint: Callable[..., Any], **options: Any) -> None:
        options["dependencies"] = list(options.get("dependencies") or [])
        methods = options.get("methods")

        def build(route: APIRoute) -> Dict[str, Any]:
            full = object.__new__(type(route))
            full.__dict__.update({k: v for k, v in route.__dict__.items() if k != _PENDING})
            original(full, path, endpoint, **options)
            return full.__dict__

        self.path, self.endpoint = path, endpoint
        self.name = get_name(endpoint) if options.get("name") is None else options["name"]
        self.methods = {m.upper() for m in (["GET"] if methods is None else methods)}
        self.dependencies = list(options["dependencies"])
        self.__dict__[_PENDING] = build

    return __init__


class _Unbuilt:

    def __init__(self, name: str) -> None:
        self.name = name

    def __get__(self, context: Any, owner: Any = None) -> Any:
        if context is None:
            raise AttributeError(self.name)
        return _fill(context, self.name)


def _declare_context(base: type) -> Callable[..., Any]:
    original = base.from_api_route
    late = {f.name: _Unbuilt(f.name) for f in dataclasses.fields(base) if f.name not in _CONTEXT_FIELDS}
    lazy = type(base.__name__, (base,), {**late, "__module__": __name__, "__doc__": "A route inside an included router, built at its first call."})

    def from_api_route(*, original_route: APIRoute, include_context: Any) -> Any:
        context = object.__new__(lazy)
        context.__dict__.update({
            "original_route": original_route, "starlette_route": None, "frontend_prefix": "", "path": include_context.path_for(original_route),
            "endpoint": original_route.endpoint, "name": original_route.name, "methods": set(original_route.methods),
            _PENDING: lambda _context: original(original_route=original_route, include_context=include_context).__dict__})
        return context

    return from_api_route


def _parameters(function: Callable[..., Any]) -> FrozenSet[str]:
    return frozenset(inspect.signature(function).parameters)


def _check() -> None:

    async def probe(item: int) -> dict:
        return {}

    context_class = getattr(fastapi_routing, "_EffectiveRouteContext", None)
    include_class = getattr(fastapi_routing, "_RouterIncludeContext", None)
    if not (dataclasses.is_dataclass(context_class) and hasattr(context_class, "from_api_route") and hasattr(include_class, "for_include")):
        raise Unsupported("the included route context is gone")
    if _parameters(context_class.from_api_route) != {"original_route", "include_context"}:
        raise Unsupported("the context builder takes other arguments")
    if hasattr(APIRoute, "__getattr__") or not {"path", "endpoint", "name", "methods", "dependencies"} <= _parameters(APIRoute.__init__):
        raise Unsupported("the route class changed")
    full = APIRoute("/probe/{item}", probe, methods=["get", "POST"])
    late = object.__new__(APIRoute)
    _declare_route(APIRoute.__init__)(late, "/probe/{item}", probe, methods=["get", "POST"])
    router = fastapi_routing.APIRouter()
    include = include_class.for_include(parent_router=router, included_router=router, prefix="/api")
    pairs = [(full, late, _ROUTE_FIELDS), (context_class.from_api_route(original_route=full, include_context=include),
                                           _declare_context(context_class)(original_route=full, include_context=include), _CONTEXT_FIELDS)]
    for built, unbuilt, fields in pairs:
        if any(getattr(built, f) != unbuilt.__dict__.get(f) for f in fields) or not set(_PATH_FIELDS) <= set(built.__dict__):
            raise Unsupported("a built route holds other values")


def install() -> bool:
    if getattr(APIRoute.__dict__.get("__getattr__"), "__module__", None) == __name__:
        return True
    try:
        _check()
    except Exception as exc:
        logger.warning("route_build_on_demand_off", reason=f"{type(exc).__name__}: {exc}", fastapi=fastapi.__version__)
        return False
    context_class = fastapi_routing._EffectiveRouteContext
    context_class.from_api_route = staticmethod(_declare_context(context_class))
    APIRoute.__init__ = _declare_route(APIRoute.__init__)
    APIRoute.__getattr__ = _route_missing
    return True
