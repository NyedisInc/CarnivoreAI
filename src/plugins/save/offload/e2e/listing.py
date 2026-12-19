
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from src.plugins.save.offload import chain
from src.plugins.save.offload import constants as C
from src.plugins.save.offload.e2e import model as M
from src.plugins.sdk.offloaded_marker import Marker
from src.plugins.sdk.session_chains import ChainSnapshot


@dataclass(frozen=True)
class ListingInputs:

    marker: Marker
    chains: Optional[chain.ChainMap]
    unreadable: str = ""


def inputs_from(marker: Marker, snapshot: Optional[ChainSnapshot], unreadable: str = "") -> ListingInputs:
    return ListingInputs(marker, chain.build(snapshot) if snapshot is not None else None, unreadable)


def _ledger_reasons(row: Dict[str, Any]) -> List[str]:
    reasons = []
    if row.get("state") != C.STATE_OFFLOADED:
        reasons.append(f"ledger state is {row.get('state')!r}, not offloaded")
    if row.get("error") or row.get("error_code"):
        reasons.append(f"ledger row carries an error ({row.get('error_code') or 'no code'})")
    return reasons


def _marker_reasons(cid: str, group: List[str], marker: Marker) -> List[str]:
    held = marker.rows.get(cid)
    if held is None:
        return ["the core marker does not list it (core would read it as an ordinary missing transcript)"]
    if set(held.sessions) != set(group):
        return [f"the core marker names {len(held.sessions)} session(s), the ledger {len(group)}"]
    return []


def _lineage_reasons(cid: str, group: List[str], chains: chain.ChainMap) -> List[str]:
    reasons = []
    missing = [s for s in group if s not in chains.sessions]
    if missing:
        reasons.append(f"{len(missing)} session row(s) the ledger names are gone, first {missing[0]}")
    untied = [s for s in group if s in chains.sessions and cid not in chains.chains.get(s, ())]
    if untied:
        reasons.append(f"the lineage does not tie it to {len(untied)} of its session(s), first {untied[0]}")
    extra = sorted(chains.owners_of(cid) - set(group))
    if extra:
        reasons.append(f"the lineage ties it to {len(extra)} session(s) the ledger does not list, first {extra[0]}")
    return reasons


def check_listing(row: Dict[str, Any], inputs: ListingInputs) -> M.Line:
    cid = str(row.get("conversation_id", "?"))
    group = [str(s) for s in row.get("group") or []]
    reasons = _ledger_reasons(row)
    unknown = []
    if inputs.marker.unreadable:
        unknown.append("the core marker cannot be read")
    else:
        reasons += _marker_reasons(cid, group, inputs.marker)
    if inputs.chains is None:
        unknown.append(f"the session rows and lineage cannot be read: {inputs.unreadable or 'no database copy'}")
    else:
        reasons += _lineage_reasons(cid, group, inputs.chains)
    if reasons:
        return M.line(cid, M.CHECK_LISTING, M.FAIL, M.first_reason(reasons) or "")
    if unknown:
        return M.line(cid, M.CHECK_LISTING, M.UNKNOWN, M.first_reason(unknown) or "")
    return M.line(cid, M.CHECK_LISTING, M.PASS, f"{len(group)} session(s) agree")
