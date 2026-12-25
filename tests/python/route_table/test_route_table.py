
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi import APIRouter, Depends, FastAPI, WebSocket
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.api.route_table import index, on_demand
from src.core.federation.peer_listener import peer_allowed_routes

ROOT = Path(__file__).resolve().parents[3]
PUBLIC = {"star": 2, "mesh": 1, "none": 0}


@pytest.fixture(scope="module")
def app_both_ways(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    folder = tmp_path_factory.mktemp("route_table")
    runs = {}
    for way in ("framework", "ours"):
        state = folder / f"state-{way}"
        state.mkdir()
        env = {**os.environ, "CLOUDE_STATE_DIR": str(state), "HOME": str(folder), "PYTHONHASHSEED": "0"}
        runs[way] = subprocess.Popen([sys.executable, "-m", "tests.python.route_table.whole_app", way, str(folder / f"{way}.json")], cwd=ROOT, env=env,
                                     stdout=subprocess.DEVNULL, stderr=(folder / f"{way}.log").open("w"))
    for way, run in runs.items():
        assert run.wait(timeout=600) == 0, (folder / f"{way}.log").read_text()[-3000:]
    return {way: json.loads((folder / f"{way}.json").read_text()) for way in runs}


def test_both_hooks_work_with_this_fastapi(app_both_ways: Dict[str, Any]) -> None:
    ours, framework = app_both_ways["ours"], app_both_ways["framework"]
    assert (ours["index"], framework["index"]) == ("RouteIndex", "method")
    assert framework["built_at_start"] == framework["declared"] == ours["declared"] > 1000
    assert ours["built_at_start"] < ours["declared"] / 10


def test_every_route_builds_to_the_same_checks(app_both_ways: Dict[str, Any]) -> None:
    ours, framework = app_both_ways["ours"]["routes"], app_both_ways["framework"]["routes"]
    assert [r["path"] for r in ours] == [r["path"] for r in framework]
    assert [(a["path"], a, b) for a, b in zip(ours, framework) if a != b] == []


def test_a_caller_with_no_login_gets_the_same_answers(app_both_ways: Dict[str, Any]) -> None:
    ours, framework = app_both_ways["ours"]["answers"], app_both_ways["framework"]["answers"]
    assert {a[0][0] for a in framework.values()} >= {299, 307, 401, 404, 405, 409}, "the requests no longer cover every kind of answer"
    assert ours.keys() == framework.keys()
    assert {k: (ours[k], framework[k]) for k in ours if ours[k] != framework[k]} == {}


def test_a_paired_computer_reaches_exactly_the_same_routes(app_both_ways: Dict[str, Any]) -> None:
    marked = app_both_ways["framework"]["marked"]
    assert len(marked) > 100
    assert app_both_ways["ours"]["marked"] == marked
    for name, extra in PUBLIC.items():
        reached = app_both_ways["ours"]["peer"][name]
        assert reached == app_both_ways["framework"]["peer"][name]
        assert len(reached) == len(marked) + extra and set(marked) <= set(reached)


def _toy(tmp_path: Path) -> FastAPI:
    (tmp_path / "a.js").write_text("a")
    app, outer, inner, late = FastAPI(), APIRouter(), APIRouter(prefix="/things"), APIRouter()

    def add(router: Any, path: str, name: str, *methods: str) -> None:
        router.add_api_route(path, lambda: PlainTextResponse(name), methods=list(methods) or ["GET"], name=name, response_model=None)

    add(inner, "/{thing}", "any thing")
    add(inner, "/fixed", "fixed, behind any thing")
    add(inner, "/fixed", "fixed post", "POST")
    add(inner, "/{thing}/x-{part}.json", "part of a word")
    add(inner, "/{number:int}/n", "a number")
    add(inner, "/{word}/n", "a word")
    add(outer, "/things/last", "last, in another router")
    add(late, "/things/{thing}", "delete a thing", "DELETE")
    add(late, "/{rest:path}", "everything", "PUT")

    @outer.websocket("/things/{thing}")
    async def socket(websocket: WebSocket, thing: str) -> None:
        """Say which thing."""
        await websocket.accept()
        await websocket.send_text(thing)
        await websocket.close()

    outer.include_router(inner)
    app.include_router(outer, prefix="/api")
    add(app, "/api/things", "the list")
    app.mount("/files", StaticFiles(directory=tmp_path))
    app.include_router(late, prefix="/api")
    add(app, "/", "home")
    return app


def test_the_index_picks_what_the_framework_picks(tmp_path: Path) -> None:
    plain, indexed = _toy(tmp_path), _toy(tmp_path)
    assert index.install(indexed)
    paths = ("/", "/api", "/api/things", "/api/things/", "/api/things/fixed", "/api/things/last", "/api/things/a/x-b.json", "/api/things/7/n", "/api/things/z/n",
             "/api/things/fixed%0A", "/api/things/last%0A", "/api/things/a/b/c", "/files/a.js", "/files", "/files/none", "/none", "/api//things")
    asked = [(m, p) for p in paths for m in ("GET", "HEAD", "POST", "PUT", "DELETE")]
    answers: List[List[Any]] = []
    for app in (plain, indexed):
        client = TestClient(app, follow_redirects=False)
        got = [client.request(m, p) for m, p in asked]
        answers.append([(m, p, r.status_code, r.text, r.headers.get("allow"), r.headers.get("location")) for (m, p), r in zip(asked, got)])
        with client.websocket_connect("/api/things/s") as socket:
            assert socket.receive_text() == "s"
        with pytest.raises(WebSocketDisconnect):
            client.websocket_connect("/api/none/s").__enter__()
    assert answers[0] == answers[1]
    assert {a[2] for a in answers[0]} == {200, 307, 404, 405}


def test_routes_that_join_or_leave_later_are_seen() -> None:
    from src.plugins.host.parked import RouteSlot

    def answering(text: str, path: str = "/cplugs/toy/{rest:path}") -> APIRouter:
        router = APIRouter()
        router.add_api_route(path, lambda: PlainTextResponse(text), response_model=None)
        return router

    app, features, slot = FastAPI(), APIRouter(), RouteSlot()
    slot.show(answering("off"))
    features.include_router(slot.router)
    app.include_router(features, prefix="/api")
    assert index.install(app)
    client = TestClient(app)
    assert client.get("/api/cplugs/toy/a").text == "off"
    slot.show(answering("on", "/cplugs/toy/a"))
    assert client.get("/api/cplugs/toy/a").text == "on"
    assert client.get("/api/cplugs/toy/b").status_code == 404
    slot.show(answering("off again"))
    assert client.get("/api/cplugs/toy/a").text == "off again"
    app.router.routes.insert(0, answering("first", "/api/cplugs/toy/a").routes[0])
    assert client.get("/api/cplugs/toy/a").text == "first"


def test_a_route_that_cannot_be_read_is_out_of_a_peers_reach() -> None:
    from src.api.peer_auth import require_peer

    assert on_demand.install(), "routes are not built on demand here"
    app = FastAPI()
    app.add_api_route("/good", lambda who=Depends(require_peer("sessions")): None)
    app.add_api_route("/broken", lambda who=Depends(require_peer("sessions")): None, status_code=204, response_model=int)
    app.add_api_route("/hidden", lambda: None, dependencies=[Depends(lambda who=Depends(require_peer("sessions")): None)])
    app.add_api_route("/open", lambda: None)
    allowed = peer_allowed_routes(app)
    assert len(allowed) == 2 and [p for p in ("/good", "/broken", "/hidden", "/open") if any(rx.match(p) for rx in allowed)] == ["/good", "/hidden"]
    with pytest.raises(AssertionError):
        TestClient(app).get("/broken")


def test_another_fastapi_is_left_alone() -> None:
    code = """
import fastapi.routing as r
r._EffectiveRouteContext = None
from src.api.route_table import index, on_demand
before = r.APIRoute.__init__
assert on_demand.install() is False and r.APIRoute.__init__ is before
from fastapi import FastAPI
from fastapi.testclient import TestClient
app = FastAPI()
app.add_api_route("/a", lambda: 1)
gone = r._IncludedRouter
del r._IncludedRouter
installed = index.install(app)
r._IncludedRouter = gone
assert installed is False
assert index.install(app)
index.RouteIndex._changed = lambda self: self.a_name_that_moved
client = TestClient(app)
assert [client.get(p).status_code for p in ("/a", "/a", "/b")] == [200, 200, 404]
"""
    run = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    said = run.stdout + run.stderr
    assert (said.count("route_build_on_demand_off"), said.count("route_index_off")) == (1, 2)


def test_no_default_limit_goes_unenforced() -> None:
    from slowapi.middleware import SlowAPIASGIMiddleware
    from src.api.auth import limiter
    from src.main import app

    held = [*limiter._default_limits, *limiter._application_limits]
    assert not held or any(m.cls is SlowAPIASGIMiddleware for m in app.user_middleware), "a default limit needs SlowAPIASGIMiddleware in src/main.py"
