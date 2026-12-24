
from __future__ import annotations

import asyncio
import subprocess
from contextlib import closing, contextmanager
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from tests.lifecycle_helpers import add_row  # noqa: F401

# ruff: noqa: E402
from src.api import federation_pack_rollup_routes as rollup_routes
from src.api import peer_auth, peer_listing_view
from src.core.computers import direction
from src.core.db import connect, db_path_for, get_meta
from src.core.db_migration import ensure_db_migrated
from src.core.db_models import META_INSTALL_ID
from src.core.federation import fed_key, grants, peer_listing, peer_token
from src.core.pack.jobs import bundle_io, gitio
from src.core.pack.jobs.engine_run import RunMixin
from src.core.pack.rollup_import import relay_export
from src.core.read_caches import peer_share
from src.main import app
from src.models import Session, SessionInfo, SessionStatus
from tests.python.federation.test_peer_listing import Mac, Reply

LIST_URL = "/api/v1/sessions/list-and-asleep"
ROLLUP_URL = "/api/v1/federation/pack/rollup"


def _row(name: str) -> SessionInfo:
    return SessionInfo(session=Session(id=f"ses_{name}", working_dir="/w", status=SessionStatus.RUNNING,
                                       created_at=datetime(2026, 9, 29)), tmux_session=name)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    ensure_db_migrated(tmp_path)
    path = db_path_for(tmp_path)
    monkeypatch.setattr(peer_auth, "open_db", lambda: connect(path, create=False))
    state = SimpleNamespace(builds=0, checks=0, entered=None, gate=None, path=path, tokens={}, grant_ids={})
    with closing(connect(path, create=False)) as conn:
        install_id = get_meta(conn, META_INSTALL_ID)
        for seed, name in enumerate(("iid-a", "iid-b"), start=5):
            pub = fed_key.public_key_b64(fed_key.DeviceKey.from_seed(bytes([seed]) * 32))
            grant = grants.create_grant(conn, peer_install_id=name, public_key=pub, label=name,
                                        scopes=("sessions", "machine"))
            state.grant_ids[name] = grant.grant_id
            state.tokens[name] = {"Authorization": f"Bearer {peer_token.mint(grant, install_id)[0]}"}

    async def owner_listing(_app_state):
        state.builds += 1
        if state.gate is not None:
            state.entered.set()
            await state.gate.wait()
        await asyncio.sleep(0.2)
        return [_row("alpha")]

    async def no_asleep(include_swarm=False):
        return []

    real_check = peer_auth._live_grant_for

    def counted_check(*args, **kwargs):
        state.checks += 1
        return real_check(*args, **kwargs)

    monkeypatch.setattr(peer_listing_view, "build_owner_listing", owner_listing)
    monkeypatch.setattr(peer_listing_view, "_peer_asleep_rows", no_asleep)
    monkeypatch.setattr(peer_listing_view, "_REPLIES", peer_share.SharedAnswers(30.0))
    monkeypatch.setattr(peer_listing_view, "_ROWS", peer_share.SharedAnswers(30.0))
    monkeypatch.setattr(peer_share, "READ_LANE", peer_share.PeerLane("reads", 2, 5.0))
    monkeypatch.setattr(peer_auth, "_live_grant_for", counted_check)
    return state


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver")


def test_many_identical_peer_reads_build_once_and_each_is_still_authorized(world):

    async def run():
        async with _http() as http:
            first = await asyncio.gather(*(http.get(LIST_URL, headers=world.tokens["iid-a"]) for _ in range(20)))
            other = await http.get(LIST_URL, headers=world.tokens["iid-b"])
            with closing(connect(world.path, create=False)) as conn:
                grants.revoke(conn, world.grant_ids["iid-a"])
            after = await http.get(LIST_URL, headers=world.tokens["iid-a"])
        return first, other, after

    first, other, after = asyncio.run(run())
    assert {r.status_code for r in first} == {200} and len({r.content for r in first}) == 1
    assert [s["tmux_session"] for s in first[0].json()["list"]] == ["alpha"]
    assert other.status_code == 200 and world.builds == 1, "the second computer reuses the rows both get alike"
    assert after.status_code == 401 and "list" not in after.json()
    assert world.checks == 22, "one permission check per request"


def test_computers_with_different_rights_never_share_an_answer(world, monkeypatch):
    monkeypatch.setattr(direction, "contained", lambda iid: iid == "iid-shut")
    monkeypatch.setattr(peer_listing, "relayed_for_peer",
                        lambda _open, _links, caller_install_id=None, include_swarm=False: [_row(f"for-{caller_install_id}")])

    async def run():
        answer = lambda who: peer_listing_view.peer_reply(app.state, who, False, True)  # noqa: E731
        return [await answer(who) for who in ("iid-a", "iid-shut", "iid-b", "iid-a")]

    a, shut, b, again = asyncio.run(run())
    assert b'"alpha"' in a and b"for-iid-a" in a and again == a
    assert b'"list":[]' in shut and b"alpha" not in shut
    assert b"for-iid-b" in b and b"for-iid-a" not in b


def test_a_full_lane_answers_try_later_and_never_an_empty_list(world, monkeypatch):
    monkeypatch.setattr(peer_share, "READ_LANE", peer_share.PeerLane("reads", 1, 0.05))

    async def run():
        world.entered, world.gate = asyncio.Event(), asyncio.Event()
        async with _http() as http:
            held = asyncio.ensure_future(http.get(LIST_URL, headers=world.tokens["iid-a"]))
            await asyncio.wait_for(world.entered.wait(), 5)
            refused = await http.get(LIST_URL, headers=world.tokens["iid-b"])
            world.gate.set()
            return await held, refused

    held, refused = asyncio.run(run())
    assert held.status_code == 200
    assert refused.status_code == 503 and refused.headers["retry-after"] == "5"
    assert "busy" in refused.text and "list" not in refused.json()


def test_one_question_at_a_time_to_a_slow_peer_and_busy_keeps_its_rows(tmp_path, monkeypatch):
    peer_listing.reset()
    a, b = Mac(tmp_path, "A"), Mac(tmp_path, "B")
    a.pair(b)
    b.pair(a)
    b.add_session("bravo")
    with closing(a.open_db()) as conn:
        peer = peer_listing.peer_hosts.get(conn, b.install_id)
    calls, gate = [], {}

    class Client:
        async def request(self, method, path, **_kw):
            calls.append(path.split("?")[0])
            if len(calls) == 1:
                await gate["open"].wait()
                served = [i.model_dump(mode="json") for i in await b.list_body(as_peer=True)]
                return Reply({"list": served, "asleep": [], "relayed": []})
            return Reply({"detail": {"code": "busy"}}, 503)

    links = SimpleNamespace(client=lambda _iid: Client(), state=lambda _iid: "connected")
    monkeypatch.setattr(peer_listing, "DEADLINE_SECONDS", 0.05)

    async def run():
        gate["open"] = asyncio.Event()
        for _ in range(5):
            await peer_listing.refresh(peer, links, a.open_db)
        pending_calls = len(calls)
        gate["open"].set()
        await peer_listing._INFLIGHT[b.install_id]
        peer_listing._PAUSE.clear()
        await peer_listing.refresh(peer, links, a.open_db, force=True)
        await peer_listing._INFLIGHT[b.install_id]
        rows = peer_listing._SNAPSHOTS[b.install_id].rows
        monkeypatch.setattr(peer_listing, "FRESH_SECONDS", 0.0)
        await peer_listing.refresh(peer, links, a.open_db)
        return pending_calls, [r.tmux_session for r in rows]

    pending_calls, rows = asyncio.run(run())
    assert pending_calls == 1
    assert rows == ["bravo"], "a busy answer leaves the last listing"
    assert calls == ["/sessions/list-and-asleep"] * 2, "no fallback to the old routes, and the pause holds the third ask"
    peer_listing.reset()


def test_identical_rollup_pulls_build_and_sign_once(world, monkeypatch):
    pages = []

    def serve(_store, _caller, _signing, **_page):
        pages.append(1)
        return {"available": True, "groups": []}

    monkeypatch.setattr(rollup_routes, "_serve", serve)
    monkeypatch.setattr(rollup_routes, "_scope_stamp", lambda _store: (True, None, ()))
    monkeypatch.setattr(rollup_routes, "_signing_for", lambda _grant: None)
    monkeypatch.setattr(rollup_routes, "_answers", peer_share.SharedAnswers(30.0))
    monkeypatch.setattr(app.state, "stats_store", object(), raising=False)

    async def run():
        async with _http() as http:
            first = await asyncio.gather(*(http.get(ROLLUP_URL, headers=world.tokens["iid-a"]) for _ in range(10)))
            other = await http.get(ROLLUP_URL, headers=world.tokens["iid-b"])
            anonymous = await http.get(ROLLUP_URL)
        return first + [other], anonymous

    served, anonymous = asyncio.run(run())
    assert {r.status_code for r in served} == {200}
    assert len(pages) == 1, "the own rows are the same for every computer"
    assert anonymous.status_code in (401, 403) and world.checks == 11


def test_the_signed_supplement_is_built_once_until_the_scope_changes(monkeypatch):
    builds, scope = [], {"allow": None}

    @contextmanager
    def no_db():
        yield None

    monkeypatch.setattr(relay_export.rollup, "allowed_projects", lambda _store: scope["allow"])
    monkeypatch.setattr(relay_export.revision, "settle", lambda _conn, _allow: frozenset())
    monkeypatch.setattr(relay_export.v2_export, "build_v2", lambda *a, **k: builds.append(1) or {"n": len(builds)})
    monkeypatch.setattr(relay_export.v2_export, "stats_revision", lambda _store: 0)
    store = SimpleNamespace(state_dir="peer-traffic-test", connect=no_db)
    relay_export._slow_parts.forget()

    pulls = [relay_export._own_v2(store, None, rev) for rev in range(1, 51)]
    assert len(builds) == 1 and all(p == {"v2": {"n": 1}, "v2_rev": 1} for p in pulls)
    scope["allow"] = frozenset({"one"})
    assert relay_export._own_v2(store, None, 51) == {"v2": {"n": 2}, "v2_rev": 51}
    relay_export._slow_parts.forget()


def test_one_git_child_tells_which_of_500_shas_are_commits_here(tmp_path, monkeypatch):
    repo = tmp_path / "repo with space"
    repo.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                               "-c", "tag.gpgsign=false", *args], check=True, capture_output=True, text=True, timeout=60).stdout.strip()

    git("init", "-q")
    (repo / "f").write_text("x")
    git("add", "f")
    git("commit", "-qm", "one")
    first = git("rev-parse", "HEAD")
    git("commit", "-qm", "two", "--allow-empty")
    head = git("rev-parse", "HEAD")
    git("tag", "-a", "v", "-m", "v", first)
    tag, tree, blob = git("rev-parse", "v"), git("rev-parse", "HEAD^{tree}"), git("rev-parse", "HEAD:f")
    asked = [f"{n:040x}" for n in range(1, 494)] + [head, first, tag, tree, blob, "", "--help\n" + head]
    assert len(asked) == 500
    real, children = gitio.run, []
    monkeypatch.setattr(bundle_io.gitio, "run", lambda *a, **k: children.append(a) or real(*a, **k))

    assert bundle_io.known_commits(str(repo / ".git"), asked) == [head, first, tag]
    assert len(children) == 1
    children.clear()
    assert RunMixin._behind(None, str(repo / ".git"), head, [*asked[:493], first]) == 1
    assert len(children) == 2
