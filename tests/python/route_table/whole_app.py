
from __future__ import annotations

import asyncio
import json
import re
import socket
import subprocess
import sys
from typing import Any, Dict, Iterator, List, Tuple

REACHED = 299
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")


def _no_way_out() -> None:
    connect = socket.socket.connect

    def refuse_connect(self: socket.socket, address: Any) -> Any:
        if self.family != socket.AF_UNIX:
            raise OSError("no network in this test")
        return connect(self, address)

    def refuse_start(*args: Any, **kwargs: Any) -> None:
        raise OSError("no program starts in this test")

    socket.socket.connect = refuse_connect  # type: ignore[method-assign]
    subprocess.Popen.__init__ = refuse_start  # type: ignore[method-assign]


def _name(call: Any) -> str:
    return f"{getattr(call, '__module__', '')}.{getattr(call, '__qualname__', type(call).__name__)}|{getattr(call, 'peer_scope', '')}"


def _tree(dependant: Any) -> List[Any]:
    params = [[kind, [(f.alias, str(f.field_info), str(f.field_info.annotation)) for f in getattr(dependant, kind)]]
              for kind in ("path_params", "query_params", "header_params", "cookie_params", "body_params")]
    return [_name(dependant.call), params, str(getattr(dependant, "own_oauth_scopes", None)), dependant.use_cache, [_tree(d) for d in dependant.dependencies]]


def _built(context: Any) -> Dict[str, Any]:
    def field(value: Any) -> Any:
        return value and [value.name, value.mode, str(value.field_info.annotation), str(value.field_info)]

    return {"path": context.path, "methods": sorted(context.methods), "name": context.name, "unique_id": context.unique_id,
            "status": context.status_code, "tags": [str(t) for t in context.tags], "tree": _tree(context.dependant), "embed": context._embed_body_fields,
            "body": field(context.body_field), "response": field(context.response_field), "item": field(context.stream_item_field),
            "responses": {str(k): field(v) for k, v in context.response_fields.items()}, "sse": context.is_sse_stream, "jsonl": context.is_json_stream,
            "answer_class": str(getattr(context.response_class, "value", context.response_class)), "description": context.description,
            "options": [str(getattr(context, n)) for n in ("include_in_schema", "deprecated", "response_model_include", "response_model_exclude", "response_model_by_alias",
                                                           "response_model_exclude_unset", "response_model_exclude_defaults", "response_model_exclude_none")],
            "regex": context.path_regex.pattern, "format": context.path_format, "converters": sorted((k, type(v).__name__) for k, v in context.param_convertors.items())}


def _marked(routes: Any, prefix: str = "") -> Iterator[str]:
    from fastapi.routing import APIRoute, APIWebSocketRoute  # noqa: PLC0415

    def calls(dependant: Any) -> Iterator[Any]:
        yield dependant.call
        for sub in dependant.dependencies:
            yield from calls(sub)

    for route in routes:
        if isinstance(route, (APIRoute, APIWebSocketRoute)):
            if any(hasattr(call, "peer_scope") for call in calls(route.dependant)):
                yield prefix + route.path
        elif hasattr(route, "original_router"):
            yield from _marked(route.original_router.routes, prefix + route.include_context.prefix)


def _requests(paths: List[Tuple[str, List[str]]], everything: bool) -> Iterator[Tuple[str, str]]:
    for template, methods in paths:
        path = re.sub(r"\{[^}]+\}", "x", re.sub(r"\{[^}:]+:(int|float)\}", "1", template))
        for method in METHODS if everything else [*methods, next(m for m in METHODS if m not in methods)]:
            yield method, path
        yield (methods or ["GET"])[0], path + "/"
    yield from (("GET", p) for p in ("/no/such/path", "/api/v1/no-such", "/static", "/static/no-such.js", "/api/v1/health%0A", "/api/v1/health\n", "//", ""))


async def _answers(app: Any, paths: List[Tuple[str, List[str]]], everything: bool) -> Dict[str, Any]:
    out: Dict[str, Any] = {}

    async def receive() -> Dict[str, Any]:
        if scope["type"] == "websocket":
            return {"type": "websocket.connect" if not sent else "websocket.disconnect", "code": 1000}
        return {"type": "http.request", "body": b"", "more_body": False}

    sockets = [("SOCKET", p) for p in ("/ws/terminal", "/ws/events", "/ws/browser", "/api/v1/federation/ws", "/ws/no-such", "/ws/events/", "/api/v1/approvals")]
    for method, path in [*_requests(paths, everything), *sockets]:
        sent: List[Dict[str, Any]] = []

        async def send(message: Dict[str, Any]) -> None:
            sent.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path, "raw_path": path.encode(), "root_path": "",
                 "scheme": "http", "query_string": b"", "headers": [(b"host", b"127.0.0.1:8000")], "client": ("203.0.113.9", 5), "server": ("127.0.0.1", 8000)}
        if method == "SOCKET":
            scope.update(type="websocket", scheme="ws", subprotocols=[])
            scope.pop("method")
        try:
            await app(scope, receive, send)
            if method == "SOCKET":
                out[f"{method} {path!r}"] = [[m["type"], m.get("code"), m.get("status")] for m in sent]
                continue
            headers = {k.decode(): v.decode() for k, v in sent[0]["headers"] if k in (b"allow", b"location", b"x-handler", b"www-authenticate")}
            headers["allow"] = ", ".join(sorted(headers.get("allow", "").split(", ")))
            answer: Any = [sent[0]["status"], headers]
        except Exception as exc:  # noqa: BLE001
            answer = ["raised", type(exc).__name__, str(exc)[:80]]
        route = scope.get("route")
        out[f"{method} {path!r}"] = [answer, getattr(route, "path", None), scope.get("path_params")]
    return out


def main(way: str, target: str, everything: bool) -> None:
    _no_way_out()
    from src.api.route_table import index, on_demand  # noqa: PLC0415

    if way == "framework":
        on_demand.install = lambda: False
        index.install = lambda app: False
    from src import main as main_module  # noqa: PLC0415
    from src.core.federation import mesh_listener, peer_listener  # noqa: PLC0415
    import fastapi.routing as fastapi_routing  # noqa: PLC0415
    from starlette.responses import Response  # noqa: PLC0415

    app = main_module.app

    def held(router: Any) -> Iterator[Any]:
        for route in router.routes:
            yield from held(route.original_router) if isinstance(route, fastapi_routing._IncludedRouter) else (route,)

    declared = [r for r in held(app.router) if isinstance(r, fastapi_routing.APIRoute)]
    out: Dict[str, Any] = {"index": type(app.router.middleware_stack).__name__, "declared": len(declared),
                           "built_at_start": sum("dependant" in r.__dict__ for r in declared)}
    out["peer"] = {name: sorted(rx.pattern for rx in peer_listener.peer_allowed_routes(app, public))
                   for name, public in (("star", None), ("mesh", mesh_listener.MESH_PUBLIC), ("none", frozenset()))}
    contexts = [c for c in fastapi_routing.iter_route_contexts(app.routes) if isinstance(c.original_route, fastapi_routing.APIRoute)]
    paths = [(c.path, sorted(c.methods)) for c in contexts]

    async def named(*, dependant: Any, values: Dict[str, Any], is_coroutine: bool) -> Response:
        return Response(status_code=REACHED, headers={"x-handler": _name(dependant.call)})

    fastapi_routing.run_endpoint_function = named
    out["answers"] = asyncio.run(_answers(app, paths, everything))
    out["routes"] = [_built(c) for c in contexts]

    out["marked"] = sorted(fastapi_routing.compile_path(path)[0].pattern for path in _marked(app.routes))
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(out, handle)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], "--every-method" in sys.argv)
