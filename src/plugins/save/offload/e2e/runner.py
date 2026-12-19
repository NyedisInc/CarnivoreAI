
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.plugins.save.offload.e2e import db_copy, guards, listing, mirror, model as M, search_probe, vault_check
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.manifest import Manifest, ManifestStore
from src.plugins.sdk import offloaded_marker, session_chains

SAMPLE_DEFAULT = 10
SEED_DEFAULT = 20261205
PROBE_CONCURRENCY = 4
_ORDER = {c: i for i, c in enumerate((M.CHECK_VAULT, M.CHECK_SEARCH, M.CHECK_LISTING, M.CHECK_MIRROR, M.CHECK_RESTORE,
                                       M.CHECK_DATABASE, M.CHECK_SEARCH_INDEX))}


class LedgerNotRead(RuntimeError):
    pass


class BadSlice(ValueError):
    pass


class MergeRefused(ValueError):
    pass


@dataclass(frozen=True)
class Options:

    vault: Path
    state: Path
    scratch: Path
    report: Path
    mirror: Path = mirror.DEFAULT_MIRROR
    sample: int = SAMPLE_DEFAULT
    seed: int = SEED_DEFAULT
    mirror_deep: bool = True
    search: Optional[search_probe.SearchFn] = None
    slice: Optional[Tuple[int, int]] = None
    reuse_copies: bool = False


def read_ledger(vault: Path) -> List[Dict[str, Any]]:
    try:
        data = json.loads((vault / K.OFFLOAD_FILE).read_bytes())
        return sorted(data["conversations"].values(), key=lambda r: str(r["conversation_id"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise LedgerNotRead(f"{type(exc).__name__}: {exc}") from exc


def _snapshot(copy: Path) -> Tuple[Optional[session_chains.ChainSnapshot], str]:
    if not copy.is_file():
        return None, "no database copy"
    from src.plugins.sdk.safe_io import connect_readonly

    try:
        with closing(connect_readonly(copy)) as conn:
            return session_chains.snapshot_from(conn), ""
    except (session_chains.SessionChainsUnreadable, sqlite3.Error) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _row_checks(rows: List[Dict[str, Any]], opts: Options, inputs: listing.ListingInputs,
                note: Callable[[str], None]) -> Tuple[List[M.Line], Dict[str, Manifest], Dict[str, search_probe.Probe]]:
    manifests, blobs = ManifestStore(opts.vault), BlobStore(opts.vault)
    overrides = search_probe.read_overrides()
    lines: List[M.Line] = []
    loaded: Dict[str, Manifest] = {}
    phrases: Dict[str, search_probe.Probe] = {}
    for done, row in enumerate(rows, 1):
        cid = str(row["conversation_id"])
        checked = vault_check.check_vault(row, manifests, blobs)
        lines += [checked.line, listing.check_listing(row, inputs), mirror.check_mirror(row, opts.vault, opts.mirror, opts.mirror_deep)]
        if checked.manifest is not None and checked.line.status == M.PASS:
            loaded[cid] = checked.manifest
            phrases[cid] = search_probe.pick_phrase(blobs, checked.manifest, overrides)
        else:
            phrases[cid] = search_probe.Probe(None, "the vault copy did not verify, so no line can be taken from it")
        if done % 25 == 0:
            note(f"checked {done}/{len(rows)}")
    return lines, loaded, phrases


async def _probes(phrases: Dict[str, search_probe.Probe], search: search_probe.SearchFn) -> List[M.Line]:
    gate = asyncio.Semaphore(PROBE_CONCURRENCY)

    async def one(cid: str, probe: search_probe.Probe) -> M.Line:
        async with gate:
            return await search_probe.probe(cid, probe, search)

    return list(await asyncio.gather(*(one(cid, probe) for cid, probe in phrases.items())))


def select_slice(rows: List[Dict[str, Any]], part: Optional[Tuple[int, int]]) -> List[Dict[str, Any]]:
    if part is None:
        return rows
    modulus, remainder = part
    if modulus < 1 or not 0 <= remainder < modulus:
        raise BadSlice("slice is MOD REM with MOD >= 1 and 0 <= REM < MOD")
    return [row for i, row in enumerate(rows) if i % modulus == remainder]


def _summary(lines: List[M.Line], head: Dict[str, Any]) -> Dict[str, Any]:
    lines = sorted(lines, key=lambda item: (item.conversation_id == M.INSTALL, item.conversation_id, _ORDER.get(item.check, 99)))
    return {**head, "overall": M.overall(lines), "totals": M.totals(lines), "lines": [item.as_json() for item in lines]}


def ledger_record(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    ids = "\n".join(sorted(str(r["conversation_id"]) for r in rows))
    return {"rows": len(rows), "digest": hashlib.sha256(ids.encode("utf-8")).hexdigest()}


def _plan_of_parts(parts: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], int, List[int]]:
    if not parts:
        raise MergeRefused("no parts to merge")
    for number, part in enumerate(parts, 1):
        if not isinstance(part, dict) or not isinstance(part.get("lines"), list) or not isinstance(part.get("conversations"), int):
            raise MergeRefused(f"part {number} is not a report of this tool (no lines or no conversation count)")
    records = {json.dumps(p.get("ledger"), sort_keys=True) for p in parts}
    if len(records) != 1 or parts[0].get("ledger") is None:
        raise MergeRefused("the parts have no ledger record, or are of different ledgers: parts made by an older tool cannot be proven to cover one ledger")
    slices = [p.get("slice") for p in parts]
    if all(item is None for item in slices):
        if len(parts) != 1:
            raise MergeRefused("several whole (unsliced) reports cannot be merged: each already covers the whole ledger")
        return parts[0]["ledger"], 1, []
    if any(item is None for item in slices) or len({item[0] for item in slices}) != 1:
        raise MergeRefused("the parts were cut differently (a whole run or different slice sizes cannot be mixed)")
    modulus = slices[0][0]
    seen = [item[1] for item in slices]
    if len(set(seen)) != len(seen):
        raise MergeRefused(f"a part is given twice (slice numbers {sorted(seen)})")
    if any(not 0 <= rem < modulus for rem in seen):
        raise MergeRefused("a part's slice number is outside its slice size")
    return parts[0]["ledger"], modulus, [rem for rem in range(modulus) if rem not in seen]


def merge_reports(parts: List[Dict[str, Any]]) -> Dict[str, Any]:
    ledger, modulus, missing = _plan_of_parts(parts)
    rank = {M.FAIL: 0, M.UNKNOWN: 1, M.PASS: 2}
    rows: List[M.Line] = []
    install: Dict[str, M.Line] = {}
    for part in parts:
        for raw in part["lines"]:
            try:
                item = M.line(raw["conversation_id"], raw["check"], raw["status"], raw.get("reason", ""))
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise MergeRefused(f"a part holds a line this tool did not write ({type(exc).__name__})") from exc
            if item.check == M.CHECK_RESTORE and item.conversation_id == M.INSTALL and part["conversations"] == 0:
                continue
            if item.conversation_id != M.INSTALL:
                rows.append(item)
            elif item.check not in install or rank[item.status] < rank[install[item.check].status]:
                install[item.check] = item
    counted = sum(p["conversations"] for p in parts)
    if missing:
        install[M.CHECK_MERGE] = M.line(M.INSTALL, M.CHECK_MERGE, M.UNKNOWN, f"part(s) {missing} of {modulus} are missing, so part of the ledger was never checked")
    elif counted != ledger["rows"]:
        install[M.CHECK_MERGE] = M.line(M.INSTALL, M.CHECK_MERGE, M.UNKNOWN, f"the parts checked {counted} conversations and the ledger holds {ledger['rows']}")
    first = parts[0]
    head = {k: first[k] for k in ("vault", "state", "mirror") if k in first}
    head.update({"mirror_reachable": all(p.get("mirror_reachable") is True for p in parts), "mirror_deep": all(p.get("mirror_deep") is True for p in parts),
                 "restore_sample": min(p.get("restore_sample", 0) for p in parts)})
    head.update({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "seconds": round(sum(p.get("seconds", 0) for p in parts), 1),
                 "parts": len(parts), "conversations": counted, "ledger": ledger})
    return _summary(rows + list(install.values()), head)


def run(opts: Options, note: Callable[[str], None] = lambda _msg: None) -> Dict[str, Any]:
    started = time.time()
    protected = {"state folder": opts.state, "vault": opts.vault, "mirror": opts.mirror}
    guards.check_report_path(opts.report, protected)
    guards.check_scratch_path(opts.scratch, protected)
    guards.check_fresh_scratch(opts.scratch, opts.reuse_copies)
    whole = read_ledger(opts.vault)
    rows = select_slice(whole, opts.slice)
    folder = opts.scratch / "state"
    copies = db_copy.check_existing(folder) if opts.reuse_copies else db_copy.copy_state(opts.state, folder)
    note(f"{len(rows)} conversations; database copies made")
    snapshot, why = _snapshot(copies.folder / db_copy.APP_DB)
    inputs = listing.inputs_from(offloaded_marker.read(copies.folder, quiet=True), snapshot, why)
    lines, loaded, phrases = _row_checks(rows, opts, inputs, note)
    with search_probe.vault_source(opts.vault):
        lines += asyncio.run(_probes(phrases, opts.search or search_probe.index_search(copies.folder)))
    note("search probes done")
    restored = vault_check.restore_sample(rows, loaded, BlobStore(opts.vault), opts.scratch, opts.sample, opts.seed)
    lines += restored or [M.line(M.INSTALL, M.CHECK_RESTORE, M.UNKNOWN, "no conversation was restored (sample 0, or none had a verified vault copy)")]
    lines += copies.lines
    return _summary(lines, {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "seconds": round(time.time() - started, 1),
                            "vault": str(opts.vault), "state": str(opts.state), "mirror": str(opts.mirror),
                            "mirror_reachable": mirror.reachable(opts.mirror), "mirror_deep": opts.mirror_deep,
                            "conversations": len(rows), "restore_sample": opts.sample, "slice": list(opts.slice) if opts.slice else None,
                            "ledger": ledger_record(whole)})


def write_report(report: Dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")


def exit_code(report: Dict[str, Any]) -> int:
    return {M.PASS: 0, M.FAIL: 1, M.UNKNOWN: 3}[report["overall"]]
