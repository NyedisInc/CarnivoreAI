
from __future__ import annotations

import time
import uuid as _uuid
from typing import AbstractSet, Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from src.core.boot_time import CHANGE_CANNOT_DETERMINE, CHANGE_REBOOTED
from src.core.session_journal_store import iso_to_epoch
from src.core.session_journal_observe import GONE_PANE_DEAD, STATE_LIVE, instance_key, was_working_measured
from src.core.session_restore_rules import plain_terminal_ended, plain_terminal_is_back

REASON_REBOOT: str = "reboot"
REASON_TMUX_SERVER_GONE: str = "tmux_server_gone"
REASON_SESSIONS_GONE: str = "sessions_gone"
REASON_UNKNOWN_BOOT: str = "unknown_boot"

OFFER_OPEN: str = "open"
OFFER_DECLINED: str = "declined"
OFFER_ACCEPTED: str = "accepted"
OFFER_SUPERSEDED: str = "superseded"

SOURCE_JOURNAL: str = "journal"

CLOSED_BY_USER: str = "closed_by_user"

SLEPT_BY_USER: str = "slept_by_user"

SLEPT_BY_TIMER: str = "slept_by_timer"

USER_STOPPED: frozenset = frozenset({CLOSED_BY_USER, SLEPT_BY_USER})

PANE_DEAD: str = "pane_dead"

NEVER_OFFERED: frozenset = USER_STOPPED | {SLEPT_BY_TIMER, PANE_DEAD}


def reopened_elsewhere(offer: Optional[Mapping[str, Any]], live_uuids: Set[str]) -> List[Dict[str, Any]]:
    if not offer or offer.get("state") != OFFER_OPEN:
        return []
    return [c for c in offer.get("candidates") or [] if c.get("session_uuid") in live_uuids]


def drop_candidates(offer: Mapping[str, Any], session_uuids: Set[str], now_iso: str) -> Dict[str, Any]:
    kept = [c for c in offer.get("candidates") or [] if c.get("session_uuid") not in session_uuids]
    out = dict(offer, candidates=kept, instances=sorted(c["instance"] for c in kept))
    if not kept:
        out.update({"state": OFFER_SUPERSEDED, "decided_at": now_iso})
    return out


def choose_reason(boot_change: str, server_running: bool) -> str:
    if boot_change == CHANGE_REBOOTED:
        return REASON_REBOOT
    if boot_change == CHANGE_CANNOT_DETERMINE:
        return REASON_UNKNOWN_BOOT
    if not server_running:
        return REASON_TMUX_SERVER_GONE
    return REASON_SESSIONS_GONE


def _declined(declined: Mapping[str, Any], session_uuid: str, instance: str) -> bool:
    rec = declined.get(session_uuid)
    return bool(rec) and rec.get("instance") == instance


def offer_candidates(
    journal: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]],
    *,
    live_instances: Set[Tuple[str, Optional[int]]],
    dead_instances: Optional[Set[Tuple[str, Optional[int]]]] = None,
    now_iso: Optional[str] = None,
    activity: Optional[Mapping[str, Any]] = None,
    boot_epoch: Optional[int] = None,
    plain_names: AbstractSet[str] = frozenset(),
) -> List[Dict[str, Any]]:
    rows = list(rows)
    by_uuid = {r.get("session_uuid"): r for r in rows if r.get("session_uuid")}
    declined = journal.get("declined") or {}
    live_uuids = {
        r.get("session_uuid") for r in rows
        if (r.get("tmux_name"), r.get("tmux_created_epoch")) in live_instances
    }
    dead = dead_instances or set()
    out: Dict[str, Dict[str, Any]] = {}

    for key, entry in (journal.get("sessions") or {}).items():
        su = entry.get("session_uuid")
        if not su or su in live_uuids:
            continue
        instance = (entry.get("tmux_name"), entry.get("tmux_epoch"))
        if instance in live_instances or instance in dead or entry.get("gone_reason") == GONE_PANE_DEAD:
            continue
        row = by_uuid.get(su)
        if row is None or row.get("archived_at") or row.get("lifecycle_source") in NEVER_OFFERED:
            continue
        was_live = entry.get("state") == STATE_LIVE or entry.get("gone_reason")
        if not was_live or _declined(declined, su, key):
            continue
        if (row.get("tmux_name"), row.get("tmux_created_epoch")) != (entry.get("tmux_name"), entry.get("tmux_epoch")):
            continue
        if plain_terminal_is_back(row, entry, plain_names) or plain_terminal_ended(row, entry):
            continue
        out[su] = _candidate(row, entry, key, SOURCE_JOURNAL, now_iso, activity, boot_epoch)

    return sorted(out.values(), key=lambda c: ((c.get("title") or c.get("tmux_name") or "").lower(), c["session_uuid"]))


def _loss_bound_iso(entry: Mapping[str, Any], now_iso: Optional[str], last_pass_at: Optional[str],
                    boot_epoch: Optional[int]) -> Optional[str]:
    if entry.get("gone_at"):
        return entry["gone_at"]
    last, now = iso_to_epoch(last_pass_at), iso_to_epoch(now_iso)
    if boot_epoch and last is not None and boot_epoch > last and (now is None or boot_epoch <= now):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(boot_epoch))
    return now_iso


def _working_of(entry: Mapping[str, Any], key: str, now_iso: Optional[str], activity: Mapping[str, Any],
                boot_epoch: Optional[int] = None) -> Optional[bool]:
    seen = (activity.get("sessions") or {}).get(key)
    measured = {"was_working": seen.get("was_working"), "was_working_at": seen.get("at")} if isinstance(seen, Mapping) else entry
    return was_working_measured(measured, _loss_bound_iso(entry, now_iso, activity.get("last_pass_at"), boot_epoch))


def _candidate(row: Mapping[str, Any], entry: Optional[Mapping[str, Any]], key: str, source: str,
               now_iso: Optional[str] = None, activity: Optional[Mapping[str, Any]] = None,
               boot_epoch: Optional[int] = None) -> Dict[str, Any]:
    entry = entry or {}
    return {
        "session_uuid": row.get("session_uuid"),
        "instance": key,
        "reason": None,
        "source": source,
        "tmux_name": row.get("tmux_name"),
        "tmux_epoch": row.get("tmux_created_epoch"),
        "title": row.get("title"),
        "folder": entry.get("cwd") or row.get("working_dir"),
        "conversation_measured": entry.get("conversation_measured"),
        "conversation_recorded": row.get("claude_session_uuid"),
        "argv": entry.get("argv"),
        "plain_terminal_measured": entry.get("plain_terminal_measured"),
        "observed_flags": entry.get("observed_flags"),
        "agent_type": row.get("agent_type"),
        "last_seen_live": entry.get("last_seen_live") or row.get("last_seen_running_at"),
        "last_work_at": row.get("last_work_at"),
        "was_working": _working_of(entry, key, now_iso, activity or {}, boot_epoch),
        "group": entry.get("group"),
        "pinned_theme": row.get("pinned_theme"),
    }


def build_offer(
    candidates: List[Dict[str, Any]],
    *,
    reason: str,
    now_iso: str,
    boot_epoch: Optional[int],
    previous_boot_epoch: Optional[int],
    previous: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    if not candidates:
        return None
    candidates = [c if c.get("reason") else {**c, "reason": reason} for c in candidates]
    instances = sorted(c["instance"] for c in candidates)
    if previous and previous.get("state") == OFFER_OPEN and sorted(previous.get("instances") or []) == instances:
        kept = dict(previous)
        kept["candidates"] = candidates
        return kept
    return {
        "id": _uuid.uuid4().hex,
        "state": OFFER_OPEN,
        "reason": reason,
        "created_at": now_iso,
        "boot_epoch": boot_epoch,
        "previous_boot_epoch": previous_boot_epoch,
        "instances": instances,
        "candidates": candidates,
    }


def fold_offer(
    previous: Optional[Mapping[str, Any]],
    fresh: List[Dict[str, Any]],
    *,
    reason: str,
    now_iso: str,
    boot_epoch: Optional[int],
) -> Tuple[Optional[Dict[str, Any]], bool]:
    kept: List[Dict[str, Any]] = []
    if previous and previous.get("state") == OFFER_OPEN:
        kept = [dict(c, reason=c.get("reason") or previous.get("reason")) for c in previous.get("candidates") or []]
    held = {c["instance"] for c in kept}
    added = [dict(c, reason=reason) for c in fresh if c["instance"] not in held]
    if not added:
        if kept:
            return dict(previous), False
        return None, False
    added_uuids = {c["session_uuid"] for c in added}
    merged = [c for c in kept if c["session_uuid"] not in added_uuids] + added
    merged.sort(key=lambda c: ((c.get("title") or c.get("tmux_name") or "").lower(), c["session_uuid"]))
    offer = build_offer(merged, reason=reason, now_iso=now_iso, boot_epoch=boot_epoch,
                        previous_boot_epoch=(previous or {}).get("previous_boot_epoch") if kept else None)
    if kept:
        offer["folded_from"] = previous.get("id")
    return offer, True


def decline(journal: Dict[str, Any], offer_id: str, now_iso: str) -> bool:
    offer = journal.get("offer")
    if not offer or offer.get("id") != offer_id or offer.get("state") != OFFER_OPEN:
        return False
    declined = dict(journal.get("declined") or {})
    for c in offer.get("candidates") or []:
        declined[c["session_uuid"]] = {"instance": c["instance"], "at": now_iso, "offer_id": offer_id}
    journal["declined"] = declined
    offer = dict(offer)
    offer.update({"state": OFFER_DECLINED, "decided_at": now_iso})
    journal["offer"] = offer
    return True


def settle_accept(
    journal: Dict[str, Any],
    offer_id: str,
    results: List[Dict[str, Any]],
    now_iso: str,
) -> bool:
    offer = journal.get("offer")
    if not offer or offer.get("id") != offer_id or offer.get("state") != OFFER_OPEN:
        return False
    offer = dict(offer)
    offer.update({"state": OFFER_ACCEPTED, "decided_at": now_iso, "results": results})
    journal["offer"] = offer
    return True
