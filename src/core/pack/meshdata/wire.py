
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import random
import threading
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Tuple

import structlog

from src.core.pack.machines.roster_v2 import RosterV2
from src.core.pack.meshdata import envelope, hlc
from src.core.pack.meshdata.store import RecordStore, View


class WireError(ValueError):
    pass


log = structlog.get_logger(__name__)

WIRE_VERSION = 1
SUMMARY_VERSION = 2
SOFT_LIMIT_BYTES = 40 * 1024
HARD_LIMIT_BYTES = 60 * 1024
MAX_BUCKETS = 512
MAX_ENTRIES_PER_REQUEST = 512
STATUS_OK, STATUS_NO_CHANGE, STATUS_SPLIT, STATUS_DIFFER = "ok", "no_change", "split", "differ"
RESULT_OK, RESULT_NO_CHANGE = "ok", "no_change"

Records = Dict[str, Dict[str, Any]]
Call = Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]
Known = Dict[Tuple[int, int], Tuple[str, str]]


class ExchangeError(Exception):
    pass


def bucket_of(name: str, buckets: int) -> int:
    return int(hashlib.sha256(name.encode("utf-8")).hexdigest()[:8], 16) % buckets


def split_map(records: Mapping[str, Any], buckets: int) -> List[Records]:
    parts: List[Records] = [{} for _ in range(buckets)]
    for name, entry in records.items():
        parts[bucket_of(name, buckets)][name] = entry
    return parts


_SPLIT_KEEP = 8
_SPLITS: "collections.OrderedDict[Tuple[int, int], Tuple[Any, List[Records]]]" = collections.OrderedDict()
_SPLIT_LOCK = threading.Lock()


def split_cached(records: Mapping[str, Any], buckets: int) -> List[Dict[str, Any]]:
    key = (id(records), buckets)
    with _SPLIT_LOCK:
        held = _SPLITS.get(key)
        if held is not None and held[0] is records:
            _SPLITS.move_to_end(key)
            return held[1]
    parts = split_map(records, buckets)
    with _SPLIT_LOCK:
        _SPLITS[key] = (records, parts)
        _SPLITS.move_to_end(key)
        while len(_SPLITS) > _SPLIT_KEEP:
            _SPLITS.popitem(last=False)
    return parts


def bucket_digests(view: View, buckets: int) -> List[str]:
    return [RecordStore.digest_of(part.values()) for part in split_cached(view.lines, buckets)]


def body_size(obj: Any) -> int:
    return len(json.dumps(obj, separators=(",", ":")).encode("utf-8"))


def plan_buckets(records: Mapping[str, Any], minimum: int = 1) -> int:
    buckets = max(1, minimum)
    sizes = {name: body_size({name: entry}) + 1 for name, entry in records.items()}
    while buckets < MAX_BUCKETS:
        parts = [0] * buckets
        counts = [0] * buckets
        for name, size in sizes.items():
            index = bucket_of(name, buckets)
            parts[index] += size
            counts[index] += 1
        if max(parts) + 2 <= SOFT_LIMIT_BYTES and max(counts) <= MAX_ENTRIES_PER_REQUEST:
            break
        buckets *= 2
    return buckets


def fit(records: Records, limit: int = HARD_LIMIT_BYTES - 1024) -> Records:
    if body_size(records) <= limit:
        return records
    names = list(records)
    random.shuffle(names)
    kept: Records = {}
    used = 2
    for name in names:
        add = body_size({name: records[name]}) + 1
        if used + add <= limit:
            kept[name] = records[name]
            used += add
    log.warning("meshdata_answer_trimmed", kept=len(kept), wanted=len(records))
    return kept


def _lower_or_absent(sent: Any, mine: Mapping[str, Any]) -> bool:
    stamp = hlc.parse_stamp(sent.get("s")) if isinstance(sent, dict) else None
    held = hlc.parse_stamp(mine["s"])
    if stamp is None or held is None or stamp != held:
        return stamp is None or held is None or stamp < held
    try:
        return envelope.body_hash(mine["v"]) > envelope.body_hash(sent.get("v"))
    except (ValueError, TypeError, RecursionError):
        return True


def handle_sync(store: RecordStore, body: Mapping[str, Any], caller_iid: str, lst: Any, now_ms: int, gen: Optional[int] = None) -> Tuple[Dict[str, Any], int]:
    buckets, bucket, records, theirs = body.get("buckets"), body.get("bucket"), body.get("records"), body.get("digests")
    if (not isinstance(buckets, int) or isinstance(buckets, bool) or not 1 <= buckets <= MAX_BUCKETS
            or not isinstance(body.get("digest"), str) or body.get("v") not in (WIRE_VERSION, SUMMARY_VERSION)):
        raise WireError("bad sync body")
    summary = body["v"] == SUMMARY_VERSION and theirs is not None
    if summary and (not isinstance(theirs, list) or len(theirs) != buckets):
        raise WireError("bad sync summary")
    if not summary and (not isinstance(bucket, int) or isinstance(bucket, bool) or not 0 <= bucket < buckets
                        or not isinstance(records, dict) or len(records) > MAX_ENTRIES_PER_REQUEST):
        raise WireError("bad sync body")
    if not isinstance(lst, RosterV2) or lst.entry(caller_iid) is None:
        return {"status": STATUS_NO_CHANGE}, 0
    store.prune(lst, gen=gen)
    if store.view(lst, caller_iid)[1] == body["digest"]:
        return {"status": STATUS_NO_CHANGE}, 0
    store.reconcile(lst, gen=gen)
    if summary:
        mine = bucket_digests(store.view(lst, caller_iid), buckets)
        return {"status": STATUS_DIFFER, "digests": {str(i): own for i, (own, their) in enumerate(zip(mine, theirs)) if own != their}}, 0
    outcome = store.offer_batch(records, caller_iid, lst, now_ms, gen=gen)
    answer: Records = {n: e for n, e in split_cached(store.servable(lst, caller_iid), buckets)[bucket].items() if _lower_or_absent(records.get(n), e)}
    if body_size(answer) > SOFT_LIMIT_BYTES and buckets < MAX_BUCKETS:
        return {"status": STATUS_SPLIT, "buckets": buckets * 2}, outcome.accepted
    return {"status": STATUS_OK, "records": fit(answer)}, outcome.accepted


def _start(store: RecordStore, lst: Any, peer_iid: str) -> Tuple[View, int]:
    view = store.view(lst, peer_iid)
    return view, plan_buckets(view[0])


def _differing(reply: Any, buckets: int) -> Dict[int, str]:
    found = reply.get("digests") if isinstance(reply, dict) and reply.get("status") == STATUS_DIFFER else None
    names = {str(i): i for i in range(buckets)}
    if not isinstance(found, dict) or any(k not in names or not isinstance(d, str) for k, d in found.items()):
        raise ExchangeError("unexpected answer")
    return {names[k]: d for k, d in found.items()}


def _newest_first(parts: List[Dict[str, Any]]) -> List[int]:
    return sorted(range(len(parts)), key=lambda i: max((entry["s"][0] for entry in parts[i].values()), default=0), reverse=True)


async def run_sync(store: RecordStore, call: Call, lst: Any, peer_iid: str, wall: Callable[[], int] = hlc.wall_ms, *, gen: Optional[int] = None,
                   known: Optional[Known] = None) -> Tuple[str, int]:
    view, buckets = await asyncio.to_thread(_start, store, lst, peer_iid)
    mine, digest = view
    accepted = 0
    for _ in range(MAX_BUCKETS.bit_length() + 1):
        parts = split_cached(mine, buckets)
        head = {"v": WIRE_VERSION if known is None else SUMMARY_VERSION, "buckets": buckets}
        pairs: Dict[int, Tuple[str, str]] = {}
        if known is None:
            order = _newest_first(parts)
        else:
            own = await asyncio.to_thread(bucket_digests, view, buckets)
            reply = await call({**head, "digest": digest, "digests": own})
            if isinstance(reply, dict) and reply.get("status") == STATUS_NO_CHANGE:
                return (RESULT_OK if accepted else RESULT_NO_CHANGE), accepted
            pairs = {i: (own[i], their) for i, their in _differing(reply, buckets).items()}
            order = [i for i, pair in pairs.items() if known.get((buckets, i)) != pair]
        restart = moved = False
        for done, index in enumerate(order, start=1):
            reply = await call({**head, "digest": digest, "bucket": index, "records": fit(parts[index])})
            status = reply.get("status") if isinstance(reply, dict) else None
            if status == STATUS_NO_CHANGE:
                return (RESULT_OK if accepted else RESULT_NO_CHANGE), accepted
            if status == STATUS_SPLIT:
                wanted = reply.get("buckets")
                if not isinstance(wanted, int) or isinstance(wanted, bool) or not buckets < wanted <= MAX_BUCKETS:
                    raise ExchangeError("bad split request")
                buckets, restart = wanted, True
                break
            if status != STATUS_OK or not isinstance(reply.get("records"), dict) or len(reply["records"]) > MAX_ENTRIES_PER_REQUEST:
                raise ExchangeError("unexpected answer")
            outcome = await asyncio.to_thread(store.offer_batch, reply["records"], peer_iid, lst, wall(), gen)
            accepted += outcome.accepted
            if known is not None and not outcome.accepted:
                known[(buckets, index)] = pairs[index]
            moved = moved or bool(outcome.accepted)
            if known is None and moved and done & (done - 1) == 0:
                digest, moved = (await asyncio.to_thread(store.view, lst, peer_iid))[1], False
        if not restart:
            return RESULT_OK, accepted
    raise ExchangeError("the peer kept asking to split")
