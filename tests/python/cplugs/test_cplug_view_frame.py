"""A15: the custom view frame, server side (#2174, epic #2063): ``sidecar_view.py`` and ``security_headers.build_view_csp``.

The real app, the real stamp middleware, a real registry and install ledger. The browser half is ``web/src/lib/cplug-ui/bridge.test.ts``.

Red mutations (each makes a named test fail):
  * ``build_view_csp`` without ``sandbox allow-scripts`` or with a script-src wider than the view's own path (the exact-policy test);
  * ``sidecar_view._file`` skipping the declared-file check or the symlink check (the declared-only and symlink tests);
  * ``view_file`` skipping the ticket check (the ticket test).
  * ``_file`` opening before the regular-file look (the fifo test hangs; #2184).
"""

from __future__ import annotations

import json
import os
import threading
from types import SimpleNamespace

import pytest

from src.plugins.host import identity, runtime, sidecar_registry
from tests.python.api_keys.conftest import bearer, client, owner_jwt  # noqa: F401

NAME, ITEM = "pet", "acme/pet"
VIEWS = [{"name": "walk", "surfaces": ["overlay", "panel"], "files": ["index.html", "pet.js", "pet.css", "art/pet.png", "art/logo.svg", "f.woff2"]}]
CPLUG = {
    "schema": 2,
    "id": NAME,
    "name": "Pet",
    "description": "A pet.",
    "version": "1.0.0",
    "kind": "plugin",
    "author": "acme",
    "run": {"cmd": ["python3", "main.py"], "mode": "rpc"},
    "ui": {"routes": ["feed"], "views": VIEWS},
}
APP_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss:; img-src 'self' data: blob:; "
           "media-src 'self' blob:; font-src 'self' data:; frame-ancestors 'none';")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A live installed ``pet`` with one declared view behind the real routes. Output: namespace(root, state, flag, key)."""
    from src.plugins.sdk import signed_links
    from src.main import app

    monkeypatch.setattr(signed_links, "settings", SimpleNamespace(load_auth_config=lambda: SimpleNamespace(jwt_secret="test-secret")))
    state = tmp_path / "state"
    root = state / "plugins" / NAME
    (root / "views" / "walk" / "art").mkdir(parents=True)
    (root / "carnivore.json").write_text(json.dumps(CPLUG))
    (root / "main.py").write_text("x = 1\n")
    v = root / "views" / "walk"
    (v / "index.html").write_text('<script src="pet.js"></script>')
    (v / "pet.js").write_text("window.x = 1")
    (v / "pet.css").write_text("body{}")
    (v / "art" / "pet.png").write_bytes(b"\x89PNG")
    (v / "art" / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    (v / "f.woff2").write_bytes(b"wOF2")
    (v / "secret.js").write_text("not declared")
    record = identity.register_install(state, NAME, ITEM, {d.id for d in runtime.definitions()})
    (state / "cplugs" / record.uuid).mkdir(parents=True, exist_ok=True)
    (state / "cplugs" / record.uuid / "views.js").write_text("the data dir")
    rows = [SimpleNamespace(item_id=ITEM, kind="cplug", source_index_url="https://index.example/v1", publisher_key_id="K")]
    before = sidecar_registry.current()
    sidecar_registry.install(sidecar_registry.SidecarRegistry(state, lambda: rows))
    assert sidecar_registry.current().reload() == 1 and sidecar_registry.find(NAME).manifest.views[0]["name"] == "walk"
    flag = {"on": True, "state": "running", "safe": {"off": False}}
    app.state.cplugs_host = runtime.Host(state, app)

    async def settled(name: str) -> None:
        """``Supervisor.settled`` for a plugin the boot has judged: nothing to wait for."""

    app.state.sidecar_runtime = SimpleNamespace(safe_mode=lambda: flag["safe"], supervisor=SimpleNamespace(state=lambda name: flag["state"], settled=settled))
    monkeypatch.setattr(runtime.Host, "enabled", lambda self, cid: flag["on"] if cid == NAME else False)
    yield SimpleNamespace(root=root, state=state, flag=flag, key=record.uuid)
    del app.state.cplugs_host
    del app.state.sidecar_runtime
    sidecar_registry.install(before)


def ticket(client, jwt, name="walk"):  # noqa: F811
    r = client.post(f"/api/v1/cplugs/{NAME}/view/{name}/ticket", headers=bearer(jwt))
    assert r.status_code == 200, r.text
    return r.json()["path"].rsplit("/", 1)[0] + "/", r.json()["path"]


def test_a_declared_file_is_served_with_the_exact_view_policy_and_a_fixed_type(client, owner_jwt, world):  # noqa: F811
    base, index = ticket(client, owner_jwt)
    r = client.get(index)
    assert r.status_code == 200
    assert b'<link rel="stylesheet" href="carnivore-frame.css">' in r.content
    assert b'<script src="pet.js"></script>' in r.content
    frame_css = client.get(base + "carnivore-frame.css")
    assert frame_css.status_code == 200 and frame_css.headers["content-type"].startswith("text/css")
    assert frame_css.headers["cross-origin-resource-policy"] == "cross-origin"
    assert "--oc-ground-page" in frame_css.text
    own = f"http://testserver{base}"
    assert r.headers["content-security-policy"] == (
        f"default-src 'none'; script-src {own}; style-src {own} 'unsafe-inline'; connect-src 'none'; img-src 'self' data: blob:; "
        f"media-src 'self' blob:; font-src {own}; frame-ancestors 'self'; sandbox allow-scripts;")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    assert "x-carnivore-own-policy" not in r.headers and r.headers["content-type"] == "text/html; charset=utf-8"
    kinds = {"pet.js": "text/javascript; charset=utf-8", "pet.css": "text/css; charset=utf-8", "art/pet.png": "image/png",
             "art/logo.svg": "image/svg+xml", "f.woff2": "font/woff2"}
    for rel, kind in kinds.items():
        got = client.get(base + rel, headers={"sec-fetch-dest": "image" if rel.endswith("svg") else "script"})
        assert got.status_code == 200 and got.headers["content-type"] == kind, rel
    assert client.get(base + "art/logo.svg", headers={"sec-fetch-dest": "iframe"}).status_code == 404


def test_every_html_view_page_carries_the_hosts_input_shim_served_from_the_views_own_path(client, owner_jwt, world):  # noqa: F811
    """#3396: Esc and the wheel cross the sandbox through the host's shim; it must be on the page, fetchable under the view's CSP, and ONLY Esc is sent up."""
    base, index = ticket(client, owner_jwt)
    page = client.get(index)
    assert b'<script src="carnivore-frame.js"></script>' in page.content
    shim = client.get(base + "carnivore-frame.js")
    assert shim.status_code == 200 and shim.headers["content-type"].startswith("text/javascript")
    assert shim.headers["content-security-policy"] == page.headers["content-security-policy"]
    assert "ui.escape" in shim.text and "'scroll'" in shim.text
    assert shim.text.count("postMessage(") == 1
    assert client.get(base.replace("/view/walk/", "/view/walk/bad") + "carnivore-frame.js").status_code == 404


def test_the_apps_own_csp_is_byte_identical_and_the_view_route_does_not_leak_its_policy(client, owner_jwt, world):  # noqa: F811
    assert client.get("/api/v1/cplugs", headers=bearer(owner_jwt)).headers["content-security-policy"] == APP_CSP
    assert client.get("/api/v1/cplugs").headers["content-security-policy"] == APP_CSP
    assert client.post(f"/api/v1/cplugs/{NAME}/view/walk/ticket", headers=bearer(owner_jwt)).headers["content-security-policy"] == APP_CSP


def test_only_declared_files_of_the_view_in_the_code_root_are_served(client, owner_jwt, world):  # noqa: F811
    base, _ = ticket(client, owner_jwt)
    assert client.get(base + "secret.js").status_code == 404
    assert client.get(base + "carnivore.json").status_code == 404 and client.get(base + "../../carnivore.json").status_code == 404
    assert client.get(base + "..%2F..%2Fcarnivore.json").status_code == 404 and client.get(base + "%2e%2e/main.py").status_code == 404
    assert client.get(base + "views.js").status_code == 404
    (world.root / "views" / "walk" / "pet.js").unlink()
    (world.root / "views" / "walk" / "pet.js").symlink_to(world.root / "main.py")
    assert client.get(base + "pet.js").status_code == 404
    (world.root / "views" / "walk" / "art").rename(world.root / "views" / "walk" / "art-real")
    (world.root / "views" / "walk" / "art").symlink_to(world.root / "views" / "walk" / "art-real")
    assert client.get(base + "art/pet.png").status_code == 404
    assert client.get(base + "index.html").status_code == 200


def test_a_bad_ticket_a_ticket_for_another_view_or_install_and_a_view_not_declared_are_404(client, owner_jwt, world):  # noqa: F811
    base, _ = ticket(client, owner_jwt)
    good = base.rstrip("/").rsplit("/", 1)[1]
    other = f"/api/v1/cplugs/{NAME}/view/other/{good}/index.html"
    assert client.get(other).status_code == 404
    assert client.get(f"/api/v1/cplugs/{NAME}/view/walk/{good}x/index.html").status_code == 404
    assert client.get(f"/api/v1/cplugs/{NAME}/view/walk/nope/index.html").status_code == 404
    assert client.get(f"/api/v1/cplugs/huddle/view/walk/{good}/index.html").status_code == 404
    assert client.post(f"/api/v1/cplugs/{NAME}/view/other/ticket", headers=bearer(owner_jwt)).status_code == 404
    assert client.post(f"/api/v1/cplugs/{NAME}/view/walk/ticket").status_code in (401, 403)
    identity.release_install(world.state, NAME)
    new = identity.register_install(world.state, NAME, ITEM, {d.id for d in runtime.definitions()})
    assert new.uuid != world.key and client.get(base + "index.html").status_code == 404


def test_a_plugin_that_is_off_or_held_answers_409_for_the_file_and_the_ticket(client, owner_jwt, world):  # noqa: F811
    base, _ = ticket(client, owner_jwt)
    world.flag["on"] = False
    for r in (client.get(base + "index.html"), client.post(f"/api/v1/cplugs/{NAME}/view/walk/ticket", headers=bearer(owner_jwt))):
        assert r.status_code == 409 and r.json()["detail"]["code"] == "cplug_disabled"
    world.flag["on"] = True
    for state in ("revoked", "crash_loop", "disabled"):
        world.flag["state"] = state
        assert client.get(base + "index.html").status_code == 409, state
    world.flag["state"] = "running"
    world.flag["safe"] = {"owner": True}
    assert client.get(base + "index.html").status_code == 409
    world.flag["safe"] = {"off": False}
    assert client.get(base + "index.html").status_code == 200


def test_the_manifest_refuses_a_view_that_could_reach_outside_its_folder():
    from src.plugins.host.plugin_manifest import from_manifest_v2
    from src.plugins.sdk.manifest_v2 import ManifestV2Error, parse_manifest_v2

    def parse(views):
        return from_manifest_v2(parse_manifest_v2({**CPLUG, "ui": {"routes": ["feed"], "views": views}}), "d")

    assert parse(VIEWS).views[0]["files"][0] == "index.html"
    for bad in ([{"name": "w", "surfaces": ["panel"], "files": ["../x.js", "index.html"]}], [{"name": "w", "surfaces": ["panel"], "files": ["/etc/passwd.js", "index.html"]}],
                [{"name": "w", "surfaces": ["panel"], "files": ["index.html", "a.exe"]}], [{"name": "w", "surfaces": ["panel"], "files": ["pet.js"]}],
                [{"name": "w", "surfaces": ["page"], "files": ["index.html"]}], [{"name": "W", "surfaces": ["panel"], "files": ["index.html"]}],
                [{"name": "w", "surfaces": ["panel"], "files": ["index.html"], "extra": 1}], [{"name": "w", "surfaces": ["panel"], "files": ["index.html", "html"]}]):
        with pytest.raises(ManifestV2Error):
            parse(bad)


def test_a_fifo_at_a_declared_path_is_refused_without_blocking(world):  # noqa: F811
    from src.plugins.host import sidecar_view

    fifo = world.root / "views" / "walk" / "fifo.js"
    os.mkfifo(fifo)
    out: list = []
    worker = threading.Thread(target=lambda: out.append(sidecar_view._file(world.root, "walk", {"files": ["fifo.js"]}, "fifo.js")), daemon=True)
    worker.start()
    worker.join(3)
    blocked = worker.is_alive()
    if blocked:
        fd = os.open(fifo, os.O_WRONLY)
        os.close(fd)
        worker.join(3)
    assert not blocked, "opening a fifo blocked the read"
    assert out == [None]


def test_the_view_policy_names_its_residual_network_channels():
    from src.security_headers import build_view_csp

    doc = build_view_csp.__doc__ or ""
    assert "WebRTC" in doc and "self-navigation" in doc and "will-frame-navigate" in doc


def test_cplug_owner_tool_refuses_peer_token_with_403_peer_forbidden(client, world, monkeypatch):  # noqa: F811
    import time
    import jwt as pyjwt
    from src.core.federation import peer_token

    monkeypatch.setattr(peer_token, "is_peer_token", lambda tok: tok.startswith("peer."))
    fake_peer = "peer." + pyjwt.encode({"typ": peer_token.PEER_TYP, "sub": "grant", "iat": int(time.time())}, "k", algorithm="HS256")
    resp = client.post(
        "/api/v1/cplug-owner/tool",
        json={"cplug_id": NAME, "tool": "pet_say", "args": {}},
        headers=bearer(fake_peer),
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "peer_forbidden"


def test_a_view_that_links_the_frame_css_itself_still_gets_the_input_shim_once():
    """RED WHEN: a page that already links carnivore-frame.css (as the plugin guide's views do) is served without the shim (#3396: Esc and the wheel were dead)."""
    from src.plugins.host.sidecar_view import _inject_frame_css

    linked = b'<!doctype html><html><head><link rel="stylesheet" href="carnivore-frame.css"><link rel="stylesheet" href="v.css"></head><body></body></html>'
    out = _inject_frame_css(linked)
    assert out.count(b'<script src="carnivore-frame.js"></script>') == 1
    assert out.count(b"carnivore-frame.css") == 1
    assert _inject_frame_css(out) == out
    bare = _inject_frame_css(b"<html><head></head><body></body></html>")
    assert bare.count(b"carnivore-frame.css") == 1 and bare.count(b'<script src="carnivore-frame.js"></script>') == 1
