from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
from starlette.requests import ClientDisconnect

from src.api import federation_mesh_data_routes as route
from src.core.notifications.sync.secrets_sync import RateLimiter
from src.core.pack.machines import capabilities as caps
from src.core.pack.meshdata import gossip, hlc, notify_kind, wire
from tests.python.pack.test_mesh_data_links import Reply, World, name_key, world  # noqa: F401

RECORDS = 3000
MUTE = "mute/session.died"


class Link:

    def __init__(self, pair: "Pair", src: str, dst: str) -> None:
        self.pair, self.src, self.dst, self.sent = pair, src, dst, []

    def connected_clients(self) -> List[Any]:
        return [(f"iid-{self.dst}", self)]

    def capabilities(self, _iid: str) -> List[str]:
        return [caps.CAP_MESH] + ([] if self.dst in self.pair.old else [caps.CAP_MESH_SYNC])

    async def request(self, _method: str, _path: str, json: Optional[dict] = None, **_kw: Any) -> Reply:
        self.sent.append(json)
        w, body = self.pair.world, copy.deepcopy(json)
        if self.dst in self.pair.old:
            assert body["v"] == 1 and "digests" not in body
            return Reply(wire.handle_sync(w.stores[self.dst], body, f"iid-{self.src}", w.lst(), hlc.wall_ms())[0])
        return Reply(await w.services[self.dst].answer(body, f"iid-{self.src}", w.lst(), None))


class Pair:

    def __init__(self, w: World, monkeypatch: Any, old: str = "", records: int = RECORDS) -> None:
        self.world, self.old, self.now = w, old, 1000.0
        monkeypatch.setattr(gossip, "time", SimpleNamespace(monotonic=lambda: self.now))
        ms = hlc.wall_ms() - 1_000_000
        entries = [(f"panel:{name_key(i)}", w.entry("z", "panel", name_key(i), f"name {i}", ms + i)) for i in range(records)]
        for name in ("a", "b"):
            for start in range(0, records, 500):
                chunk = dict(entries[start:start + 500])
                assert w.stores[name].offer_batch(chunk, "iid-z", w.lst(), hlc.wall_ms()).accepted == len(chunk)
        self.links = {"a": Link(self, "a", "b"), "b": Link(self, "b", "a")}
        self.due: Dict[str, List[float]] = {"a": [], "b": []}
        for n, link in self.links.items():
            svc = w.services[n] = gossip.Gossip(w.stores[n], links_getter=lambda link=link: link, signing=w.signing[n], held_list=w.lst, label=lambda n=n: n,
                                                app_version="1.0", own_iid=f"iid-{n}", members=lambda _lst: [])
            svc.wake = lambda delay=0.0, n=n: self.due[n].append(self.now + delay)

    def run(self, name: str) -> int:
        link = self.links[name]
        before = len(link.sent)
        self.due[name].clear()
        asyncio.run(self._old_pass(link) if name in self.old else self.world.services[name].pass_once())
        return len(link.sent) - before

    async def _old_pass(self, link: Link) -> None:
        w, peer = self.world, f"iid-{link.dst}"
        w.services[link.src]._publish(w.lst())  # noqa: SLF001
        mine, digest = w.stores[link.src].view(w.lst(), peer)
        buckets = wire.plan_buckets(mine)
        for index, part in enumerate(wire.split_map(mine, buckets)):
            answer = (await link.request("POST", gossip.SYNC_PATH, json={"v": 1, "digest": digest, "buckets": buckets, "bucket": index, "records": part})).json()
            if answer["status"] == "no_change":
                return
            assert answer["status"] == "ok"
            w.stores[link.src].offer_batch(answer["records"], peer, w.lst(), hlc.wall_ms())

    def equal(self) -> bool:
        w = self.world
        return w.stores["a"].view(w.lst(), "iid-b")[1] == w.stores["b"].view(w.lst(), "iid-a")[1]

    def holds(self, name: str, key: str, value: Any) -> bool:
        row = self.world.stores[name].kind_rows(self.world.lst(), "panel").get(key)
        return row is not None and row[0] == value

    def settle(self) -> None:
        for _ in range(6):
            self.run("a"), self.run("b")
            self.now += gossip.WALK_REST_SECONDS + 1
        assert self.equal()


@pytest.fixture()
def pair(world, monkeypatch):  # noqa: F811
    return lambda **kw: Pair(world(["a", "b"]), monkeypatch, **kw)


def _refused_by_b(p: Pair, monkeypatch: Any) -> None:
    monkeypatch.setattr(notify_kind, "_GATES", {})
    monkeypatch.setattr(notify_kind, "_FRESH", set())
    notify_kind.set_gate("iid-a", False, ())
    notify_kind.set_gate("iid-b", True, ())
    w = p.world
    assert w.stores["a"].put_own("notify", MUTE, {"val": True, "ver": [3, "n_a"]}, w.signing["a"], lst=w.lst())


def test_equal_stores_cost_one_request_and_one_change_among_thousands_costs_two(pair):
    p = pair()
    p.settle()
    assert wire.plan_buckets(p.world.stores["a"].servable(p.world.lst(), "iid-b")) >= 16
    for name in ("a", "b"):
        p.world.services[name]._settled.clear()  # noqa: SLF001
        assert p.run(name) == 1
    assert p.world.panel("a", name_key(7), "renamed")
    assert p.run("a") == 2 and p.holds("b", name_key(7), "renamed") and p.equal()
    assert p.world.panel("b", name_key(2999), "again")
    p.world.services["a"]._settled.clear()  # noqa: SLF001
    assert p.run("a") == 2 and p.holds("a", name_key(2999), "again") and p.equal()
    assert p.run("a") <= 1 and p.run("b") <= 1


def test_a_bucket_that_can_never_agree_is_exchanged_once_until_a_side_or_a_gate_moves(pair, monkeypatch):
    p = pair()
    p.settle()
    _refused_by_b(p, monkeypatch)
    assert p.run("a") == 2 and not p.equal()
    assert p.run("a") == 0 and p.world.services["a"].last_results["iid-b"] == "settled"
    for i in range(3):
        assert p.world.panel("a", name_key(i), "renamed")
        assert p.run("a") == 2 and p.holds("b", name_key(i), "renamed")
    p.run("b")
    notify_kind.set_gate("iid-b", False, ())
    assert p.run("b") == 2 and p.equal()


def test_an_old_computer_converges_in_both_roles_and_a_change_reaches_it_in_a_few_requests(pair):
    p = pair(old="b")
    p.settle()
    assert p.world.panel("a", name_key(7), "renamed")
    assert p.run("a") <= 3 and p.holds("b", name_key(7), "renamed") and p.equal()
    p.now += gossip.WALK_REST_SECONDS + 1
    assert p.world.panel("b", name_key(8), "from b")
    assert p.run("b") > 1 and p.holds("a", name_key(8), "from b") and p.equal()


def _storm(p: Pair, seconds: int) -> Dict[str, Any]:
    w, count, took = p.world, 0, {}
    start = p.now
    for t in range(seconds):
        p.now = start + t
        if t % 10 == 0:
            for n in ("a", "b"):
                w.stores[n].put_own("status", f"iid-{n}", w.stores[n].kind_rows(w.lst(), "status")[f"iid-{n}"][0], w.signing[n], force=True)
            p.due["a"].append(p.now)
        if t == 100:
            assert w.panel("a", name_key(11), "a was here") and w.panel("b", name_key(12), "b was here")
            p.due["a"].append(p.now)
        if t % 3 == 0:
            count += p.run("b")
        if p.due["a"] and min(p.due["a"]) <= p.now:
            count += p.run("a")
        for n, key, value in (("b", name_key(11), "a was here"), ("a", name_key(12), "b was here")):
            if n not in took and p.holds(n, key, value):
                took[n] = t - 100
    return {"requests": count, "took": took}


@pytest.mark.parametrize("dead", [False, True])
def test_a_storming_old_computer_is_held_off_and_every_change_still_arrives_within_a_minute(pair, monkeypatch, dead):
    p = pair(old="b", records=1200)
    p.settle()
    if dead:
        _refused_by_b(p, monkeypatch)
    held = _storm(p, 240)
    assert set(held["took"]) == {"a", "b"} and max(held["took"].values()) <= 60, held
    monkeypatch.setattr(gossip, "WALK_REST_SECONDS", 0.0)
    for name in (11, 12):
        assert p.world.panel("a", name_key(name), "reset")
    p.run("a")
    free = _storm(p, 240)
    assert held["requests"] * (5 if dead else 1) < free["requests"], (held, free)


def test_the_delayed_wake_fires_once_and_an_urgent_one_overtakes_it(world, monkeypatch):  # noqa: F811
    w = world(["a"])
    svc = gossip.Gossip(w.stores["a"], links_getter=lambda: None, signing=w.signing["a"], held_list=w.lst, label=lambda: "a", app_version="1.0", own_iid="iid-a")
    monkeypatch.setattr(gossip, "DEBOUNCE_SECONDS", 0.0)
    passes: List[float] = []

    async def scenario() -> None:
        loop = asyncio.get_running_loop()

        async def one() -> None:
            passes.append(loop.time())

        monkeypatch.setattr(svc, "pass_once", one)
        task = asyncio.create_task(svc.run())
        await asyncio.sleep(0.05)
        assert len(passes) == 1
        svc.wake(0.2), svc.wake(5.0)
        await asyncio.sleep(0.05)
        assert len(passes) == 1
        await asyncio.sleep(0.4)
        assert len(passes) == 2
        svc.wake(0.2), svc.wake()
        await asyncio.sleep(0.05)
        assert len(passes) == 3
        await asyncio.sleep(0.4)
        assert len(passes) == 3
        task.cancel()

    asyncio.run(scenario())


def test_a_bad_summary_is_refused_and_a_computer_off_the_list_learns_nothing(pair):
    p = pair(records=20)
    w = p.world
    good = {"v": 2, "digest": "x", "buckets": 2, "digests": ["x", "y"]}
    for bad in ({"digests": ["x"]}, {"digests": {"0": "x"}}, {"buckets": 0}, {"buckets": True}, {"buckets": 100000}, {"digest": 4}, {"v": 3}, {"digests": None}):
        with pytest.raises(ValueError):
            wire.handle_sync(w.stores["a"], {**good, **bad}, "iid-b", w.lst(), hlc.wall_ms())
    answer, accepted = wire.handle_sync(w.stores["a"], good, "iid-b", w.lst(), hlc.wall_ms())
    assert answer["status"] == "differ" and set(answer["digests"]) == {"0", "1"} and accepted == 0
    assert wire.handle_sync(w.stores["a"], good, "iid-stranger", w.lst(), hlc.wall_ms()) == ({"status": "no_change"}, 0)
    for reply in ({"status": "ok", "records": {}}, {"status": "differ"}, {"status": "differ", "digests": {"9999": "x"}}, {"status": "differ", "digests": {"0": 1}}):
        async def call(_body: Dict[str, Any], reply: Dict[str, Any] = reply) -> Dict[str, Any]:
            return reply

        with pytest.raises(wire.ExchangeError):
            asyncio.run(wire.run_sync(w.stores["a"], call, w.lst(), "iid-b", known={}))


def test_a_caller_that_gave_up_is_not_a_server_error(pair, monkeypatch):
    p = pair(records=1)
    monkeypatch.setattr(route, "_limiter", RateLimiter(limit=5, window=60.0))
    monkeypatch.setattr("src.core.pack.machines.exchange.RUNTIME", SimpleNamespace(held_list=p.world.lst))
    monkeypatch.setattr(gossip, "ACTIVE", p.world.services["a"])

    async def gone(*_a: Any, **_k: Any) -> bytes:
        raise ClientDisconnect()

    monkeypatch.setattr(route, "read_capped_body", gone)
    principal = SimpleNamespace(is_peer=True, grant=SimpleNamespace(peer_install_id="iid-b"))
    assert asyncio.run(route.post_sync(None, principal)).status_code == 499  # type: ignore[arg-type]
