
from __future__ import annotations

import asyncio
import random
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import structlog

from src.core.computers import direction
from src.core.federation.peer_client import PeerRefused, PeerUnreachable
from src.core.pack.machines import capabilities, exchange
from src.core.pack.machines.roster_v2 import RosterV2
from src.core.pack.machines.settings_sign import Signing
from src.core.pack.meshdata import hlc, status, wire, withhold
from src.core.pack.meshdata.store import FILENAME, RecordStore

log = structlog.get_logger(__name__)

SYNC_PATH = "/federation/pack/mesh/sync"
DEBOUNCE_SECONDS = 2.0
PERIODIC_SECONDS = 600.0
JITTER_FRACTION = 0.2
MAX_CONCURRENT_PEERS = 2
HEARTBEAT_SECONDS = 900
WALK_REST_SECONDS = 45.0
RELAY_SECONDS = 10.0

ACTIVE: Optional["Gossip"] = None
STORE_PATH: Optional[Path] = None

STEPS: List[Callable[[Any, Any], Any]] = []


PREPARE: List[Callable[[Any, Any], None]] = []


def add_prepare(fn: Callable[[Any, Any], None]) -> None:
    if fn not in PREPARE:
        PREPARE.append(fn)


def add_step(fn: Callable[[Any, Any], Any]) -> None:
    if fn not in STEPS:
        STEPS.append(fn)


def wake() -> None:
    active = ACTIVE
    if active is not None:
        active.wake()


def heard_now() -> Dict[str, Dict[str, Any]]:
    active = ACTIVE
    if active is None:
        return {}
    try:
        return active.store.heard(active.held_list(), hlc.wall_ms())
    except sqlite3.Error as exc:
        log.warning("meshdata_heard_failed", error=type(exc).__name__)
        return {}


def wake_on_link(_peer: str) -> None:
    wake()


def member_links(lst: Any, own_iid: str, registry: Any, mesh_api: Any) -> List[Tuple[str, Any]]:
    if registry is None or not capabilities.mesh_on() or not isinstance(lst, RosterV2) or direction.listed_one_way(lst, own_iid):
        return []
    from src.core.computers import mesh_choice
    eligible = set(mesh_choice.eligible_ids(lst, own_iid))
    return [(iid, client) for iid, client in registry.connected()
            if iid in eligible and mesh_api.trusted(iid) is not None and not mesh_api.on_demand(iid)
            and capabilities.has(registry.capabilities(iid), capabilities.CAP_MESH)
            and not direction.contained(iid) and not direction.listed_one_way(lst, iid) and not direction.is_one_way_toward(iid)]


class Gossip:

    def __init__(self, store: RecordStore, *, links_getter: Callable[[], Any], signing: Signing, held_list: Callable[[], Any],
                 label: Callable[[], str], app_version: str, own_iid: str, up_since_ms: Optional[int] = None,
                 members: Optional[Callable[[Any], List[Tuple[str, Any]]]] = None) -> None:
        self.store, self.signing, self.held_list = store, signing, held_list
        self._links, self._label, self._version, self._iid = links_getter, label, app_version, own_iid
        self._up_since = up_since_ms if up_since_ms is not None else hlc.wall_ms()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._wake: Optional[asyncio.Event] = None
        self._timer: Optional[asyncio.TimerHandle] = None
        self.last_results: Dict[str, str] = {}
        self._members_fn = members
        self._settled: Dict[str, Tuple[str, float]] = {}
        self._rest: Dict[str, Tuple[float, int, bool]] = {}
        self._owed: Set[str] = set()
        self._known: Dict[str, Tuple[tuple, float, wire.Known]] = {}
        self.pass_gen: Optional[int] = None

    def _members(self, lst: Any) -> List[Tuple[str, Any]]:
        if self._members_fn is not None:
            return self._members_fn(lst)
        from src.core.federation import mesh_peers
        from src.core.computers import mesh
        return member_links(lst, self._iid, mesh_peers.REGISTRY, mesh)

    def member_pairs(self, lst: Any) -> List[Tuple[str, Any]]:
        return self._members(lst)

    def wake(self, delay: float = 0.0) -> None:
        loop = self._loop
        if loop is not None and self._wake is not None:
            loop.call_soon_threadsafe(self._arm, delay)

    def _arm(self, delay: float) -> None:
        if delay > 0 and self._timer is not None and self._timer.when() <= self._loop.time() + delay:
            return
        self._disarm()
        if delay > 0:
            self._timer = self._loop.call_later(delay, self._arm, 0.0)
        else:
            self._wake.set()

    def _disarm(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _speaks_summary(self, iid: str) -> bool:
        from src.core.federation import mesh_peers
        return any(src is not None and capabilities.has(src.capabilities(iid), capabilities.CAP_MESH_SYNC) for src in (self._links(), mesh_peers.REGISTRY))

    def _known_for(self, iid: str, lst: Any) -> wire.Known:
        rules = self.store.rules(lst, iid)
        held = self._known.get(iid)
        if held is None or held[0] != rules or time.monotonic() - held[1] >= PERIODIC_SECONDS:
            held = self._known[iid] = (rules, time.monotonic(), {})
            self._settled.pop(iid, None)
        return held[2]

    def _note_walk(self, iid: str, buckets: int, status: Any) -> None:
        equal = status == wire.STATUS_NO_CHANGE
        self._rest[iid] = (time.monotonic(), wire.MAX_BUCKETS if equal else buckets, not equal)

    def _rest_left(self, iid: str) -> float:
        held = self._rest.get(iid)
        return max(0.0, held[0] + WALK_REST_SECONDS - time.monotonic()) if held is not None else 0.0

    def _accepted(self, news: int) -> None:
        self.wake(0.0 if self.store.news != news else RELAY_SECONDS)

    async def answer(self, body: Dict[str, Any], caller: str, lst: Any, gen: Optional[int]) -> Dict[str, Any]:
        buckets = body.get("buckets")
        walk = body.get("v") == wire.WIRE_VERSION and isinstance(buckets, int) and buckets > 1 and isinstance(lst, RosterV2) and lst.entry(caller) is not None
        if (walk and body.get("bucket") == 0 and self._rest_left(caller) and buckets <= self._rest[caller][1]
                and any(iid == caller for iid, _client in self.peers(lst))):
            self._owed.add(caller)
            self.wake(RELAY_SECONDS)
            return {"status": wire.STATUS_NO_CHANGE}
        news = self.store.news
        answer, accepted = await asyncio.to_thread(wire.handle_sync, self.store, body, caller, lst, hlc.wall_ms(), gen)
        if walk:
            self._note_walk(caller, buckets, answer["status"])
        if accepted:
            self._accepted(news)
        return answer

    def _publish(self, lst: Any, member_ids: Optional[List[str]] = None, gen: Optional[int] = None) -> None:
        for hook in list(PREPARE):
            try:
                hook(self, lst)
            except Exception as exc:  # noqa: BLE001
                log.warning("meshdata_prepare_failed", error=type(exc).__name__)
        self.store.reconcile(lst, self.signing, gen=gen)
        self.store.prune(lst, gen=gen)
        links = self._links()
        ids = [iid for iid, _client in links.connected_clients()] if links is not None else []
        ids += [i for i in (member_ids or []) if i not in ids]
        card = status.build(self._label(), self._version, [i for i in ids if lst.entry(i) is not None], self._up_since)
        last = self.store.own_stamp_ms(status.KIND, self._iid)
        due = last is None or hlc.wall_ms() - last >= HEARTBEAT_SECONDS * 1000
        self.store.put_own(status.KIND, self._iid, card, self.signing, force=due, gen=gen)
        self.store.put_own(withhold.KIND, self._iid, withhold.build(direction.one_way_ids()), self.signing, gen=gen)
        self.store.gc(hlc.wall_ms())

    def peers(self, lst: Any) -> List[Any]:
        links = self._links()
        star = [] if links is None else [
            (iid, client) for iid, client in links.connected_clients()
            if capabilities.has(links.capabilities(iid), capabilities.CAP_MESH) and lst.entry(iid) is not None
            and not direction.contained(iid) and not direction.listed_one_way(lst, iid) and not direction.is_one_way_toward(iid)]
        seen = {iid for iid, _client in star}
        return star + [(iid, client) for iid, client in self._members(lst) if iid not in seen]

    async def _one(self, iid: str, client: Any, lst: Any, slots: asyncio.Semaphore, gen: Optional[int] = None) -> None:
        post = exchange.post_via(client)
        known = self._known_for(iid, lst) if self._speaks_summary(iid) else None
        calls = 0

        async def call(body: Dict[str, Any]) -> Dict[str, Any]:
            nonlocal calls
            code, answer = await post("POST", SYNC_PATH, body)
            if code != 200 or not isinstance(answer, dict):
                raise wire.ExchangeError(f"http {code}")
            calls += 1
            if known is None and (calls > 1 or answer.get("status") == wire.STATUS_NO_CHANGE):
                self._note_walk(iid, wire.MAX_BUCKETS, answer.get("status"))
            return answer

        async with slots:
            digest = (await asyncio.to_thread(self.store.view, lst, iid))[1]
            held = self._settled.get(iid)
            owed = iid in self._owed
            if held is not None and held[0] == digest and time.monotonic() - held[1] < PERIODIC_SECONDS and not owed:
                self.last_results[iid] = "settled"
                return
            if known is None and self._rest_left(iid) and self._rest[iid][2]:
                self.last_results[iid] = "resting"
                self.wake(self._rest_left(iid))
                return
            self._owed.discard(iid)
            news = self.store.news
            try:
                result, accepted = await wire.run_sync(self.store, call, lst, iid, gen=gen, known=known)
            except (wire.ExchangeError, PeerUnreachable, PeerRefused, TimeoutError, OSError) as exc:
                self._settled.pop(iid, None)
                self.last_results[iid] = type(exc).__name__
                log.info("meshdata_sync_failed", peer=iid, error=type(exc).__name__)
                if owed:
                    self._owed.add(iid)
                    self.wake(WALK_REST_SECONDS)
                return
        self.last_results[iid] = result
        if result == wire.RESULT_OK and not accepted:
            if iid not in self._settled:
                log.info("meshdata_pair_unsettled", peer=iid)
            self._settled[iid] = (digest, time.monotonic())
        else:
            self._settled.pop(iid, None)
        if accepted:
            log.info("meshdata_sync_accepted", peer=iid, accepted=accepted)
            self._accepted(news)

    async def pass_once(self) -> None:
        gen = self.pass_gen = self.store.generation
        lst = await asyncio.to_thread(self.held_list)
        if not isinstance(lst, RosterV2):
            return
        for memory in (self._settled, self._rest, self._known):
            for gone in [k for k in memory if lst.entry(k) is None]:
                del memory[gone]
        self._owed = {k for k in self._owed if lst.entry(k) is not None}
        member_ids = [iid for iid, _client in self._members(lst)]
        await asyncio.to_thread(self._publish, lst, member_ids, gen)
        for step in list(STEPS):
            try:
                await step(self, lst)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("meshdata_step_failed", error=type(exc).__name__)
        slots = asyncio.Semaphore(MAX_CONCURRENT_PEERS)
        await asyncio.gather(*(self._one(iid, client, lst, slots, gen) for iid, client in self.peers(lst)))

    async def run(self) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        self._wake.set()
        woken = True
        while True:
            if woken:
                await asyncio.sleep(DEBOUNCE_SECONDS)
            self._wake.clear()
            self._disarm()
            try:
                await self.pass_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("meshdata_pass_failed", error=type(exc).__name__)
            period = PERIODIC_SECONDS * (1 + random.uniform(-JITTER_FRACTION, JITTER_FRACTION))
            try:
                await asyncio.wait_for(self._wake.wait(), period)
                woken = True
            except asyncio.TimeoutError:
                woken = False


def forget_pack(own_iid: str) -> bool:
    active = ACTIVE
    if active is not None:
        active.store.clear()
        return True
    if STORE_PATH is None or not STORE_PATH.exists():
        return False
    RecordStore(STORE_PATH, own_iid).clear()
    return True


async def start(*, state_dir: Callable[[], Any], links_getter: Callable[[], Any], signing: Signing, held_list: Callable[[], Any],
                label: Callable[[], str], app_version: str, own_iid: str) -> None:
    global ACTIVE, STORE_PATH
    if not capabilities.mesh_on():
        return
    STORE_PATH = Path(state_dir()) / FILENAME
    try:
        store = await asyncio.to_thread(RecordStore, STORE_PATH, own_iid, hlc.wall_ms, signing)
    except (sqlite3.DatabaseError, OSError) as exc:
        log.warning("meshdata_store_unavailable", error=type(exc).__name__)
        return
    service = Gossip(store, links_getter=links_getter, signing=signing, held_list=held_list, label=label, app_version=app_version, own_iid=own_iid)
    ACTIVE = service
    try:
        await service.run()
    finally:
        ACTIVE = None
