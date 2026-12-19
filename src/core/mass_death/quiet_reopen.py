
from __future__ import annotations

from typing import AbstractSet, Any, Dict, Iterable, List, Mapping, Set, Tuple

from src.core.mass_death import interrupted
from src.core.session_restore_offer import OFFER_OPEN, drop_candidates, reopened_elsewhere
from src.core.session_restore_rules import plain_terminal_is_back


def _returned_terminals(offer: Mapping[str, Any], by_uuid: Mapping[Any, Mapping[str, Any]], plain_names: AbstractSet[str]) -> Set[str]:
    if offer.get("state") != OFFER_OPEN:
        return set()
    return {c["session_uuid"] for c in offer.get("candidates") or []
            if c["session_uuid"] in by_uuid and plain_terminal_is_back(by_uuid[c["session_uuid"]], c, plain_names)}


def take(journal: Dict[str, Any], rows: Iterable[Mapping[str, Any]], live_instances: Set[Tuple[str, Any]],
         now_iso: str, plain_names: AbstractSet[str] = frozenset()) -> List[interrupted.Target]:
    offer = journal.get("offer")
    if not offer or interrupted.any_accepting():
        return []
    by_uuid = {r.get("session_uuid"): r for r in rows}
    live_rows = {su: r for su, r in by_uuid.items()
                 if (r.get("tmux_name"), r.get("tmux_created_epoch")) in live_instances}
    back = reopened_elsewhere(offer, set(live_rows))
    terminals = _returned_terminals(offer, by_uuid, plain_names)
    if not back and not terminals:
        return []
    journal["offer"] = drop_candidates(offer, {c["session_uuid"] for c in back} | terminals, now_iso)
    return [(live_rows[c["session_uuid"]]["tmux_name"], c.get("was_working")) for c in back]
