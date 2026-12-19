
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

import structlog

from src.core.session_chat import matcher, states
from src.core.session_chat.ports import (
    OFFER_SEND_IT, REASON_LEFT, STOP_UNKNOWN, EventFeed, FeedPage, Row, RowStore,
)

log = structlog.get_logger(__name__)

MAX_PAGES: int = 8
MAX_HOPS: int = 4
REASON_REWRITTEN: str = "transcript_rewritten"
REASON_CONVERSATION_CHANGED: str = "conversation_changed"
REASON_SENT_BY_OWNER: str = "sent_in_terminal"
REASON_SESSION_ENDED: str = "session_ended"
REASON_SESSION_RESTARTED: str = "session_restarted"
IN_FLIGHT: FrozenSet[str] = frozenset({states.SUBMITTED, states.HELD_BY_CLAUDE})


@dataclass
class Deps:

    store: RowStore
    feed: EventFeed
    notify: Callable[[str], None]
    locks: Dict[str, asyncio.Lock] = field(default_factory=dict)

    def lock_for(self, session_uuid: str) -> asyncio.Lock:
        return self.locks.setdefault(session_uuid, asyncio.Lock())


def tracked_of(row: Row) -> matcher.Tracked:
    return matcher.Tracked(
        row_id=row["id"], state=row["state"], body=matcher.canon(row["body"]), conv=row["conv"], after=int(row["after"] or 0),
        ids=frozenset(json.loads(row["ids"] or "[]")), queue_event=row["queue_event"], bound_event=row["bound_event"],
        bound_offset=row["bound_offset"], turn=row["turn"], reason=row["reason"], judge_after=int(row.get("post_mark") or 0),
        min_t=row.get("pasted_at") or row.get("created_at"))


def _fields_of(old: Row, new: matcher.Tracked, page: Optional[FeedPage]) -> Dict[str, Any]:
    if new.conv != old["conv"]:
        after, serial = new.after, None
    elif page is not None and page.end > new.after:
        after, serial = page.end, page.serial
    else:
        after, serial = new.after, old["after_serial"]
    wanted = {"state": new.state, "reason": new.reason, "conv": new.conv, "after": after, "after_serial": serial,
              "queue_event": new.queue_event, "bound_event": new.bound_event, "bound_offset": new.bound_offset, "turn": new.turn}
    fields = {key: value for key, value in wanted.items() if old.get(key) != value}
    if int(old.get("post_mark") or 0) != new.judge_after:
        fields["post_mark"] = new.judge_after
    return fields


def _read_page(feed: EventFeed, session_uuid: str, conv: str, group: Sequence[Row], claimed: frozenset,
               hold_back: frozenset = frozenset()) -> Tuple[FeedPage, matcher.Outcome]:
    start = min(group, key=lambda r: int(r["after"] or 0))
    page = feed.read(session_uuid, conv, int(start["after"] or 0), start["after_serial"])
    if page.reset:
        return page, matcher.Outcome(rows=tuple(tracked_of(r) for r in group), changed=frozenset())
    tracked = [tracked_of(r) for r in group]
    return page, matcher.advance(tracked, page.events, lambda e: feed.text_of(session_uuid, e), claimed, hold_back)


async def _matchable_rows(store: RowStore, session_uuid: str) -> List[Row]:
    rows = await asyncio.to_thread(store.for_session, session_uuid, states.MATCHABLE)
    return [r for r in rows if r["state"] != states.SENDING or (r["conv"] and r["sent_at_pos"] is not None)]


async def _looking_bodies(store: RowStore, session_uuid: str, group: Sequence[Row]) -> frozenset:
    inside = {r["id"] for r in group}
    rows = await asyncio.to_thread(store.for_session, session_uuid, matcher.LOOKING)
    return frozenset(matcher.canon(r["body"]) for r in rows if r["id"] not in inside)


def _stop_eligible(row: Row) -> bool:
    return row["state"] == states.UNCERTAIN and row["reason"] != REASON_LEFT and row["stop_kind"] not in (None, STOP_UNKNOWN)


async def _settle_offers(store: RowStore, rows: Sequence[Row], at_end: bool) -> bool:
    moved = False
    for row in rows:
        if not at_end:
            continue
        offer = OFFER_SEND_IT if _stop_eligible(row) and not row["bound_event"] and not row["queue_event"] else None
        if row["offer"] != offer:
            await asyncio.to_thread(store.update, row["id"], offer=offer)
            moved = True
    return moved


async def _restart_after_rewrite(deps: Deps, group: Sequence[Row]) -> bool:
    changed = False
    for row in group:
        fields: Dict[str, Any] = {"after": 0, "after_serial": None, "post_mark": 0}
        if row["state"] in states.UNBOUND:
            fields.update(state=states.UNCERTAIN, reason=REASON_REWRITTEN)
        else:
            fields.update(bound_offset=0, turn=None)
        fields = {k: v for k, v in fields.items() if row.get(k) != v}
        if fields:
            await asyncio.to_thread(deps.store.update, row["id"], **fields)
            changed = True
    return changed


@dataclass
class GroupResult:

    changed: bool = False
    switched: bool = False
    at_end: bool = False


async def _reconcile_group(deps: Deps, session_uuid: str, conv: str, claimed: frozenset) -> GroupResult:
    result = GroupResult()
    for _ in range(MAX_PAGES):
        group = [r for r in await _matchable_rows(deps.store, session_uuid) if r["conv"] == conv]
        if not group:
            result.at_end = True
            return result
        hold_back = await _looking_bodies(deps.store, session_uuid, group)
        page, outcome = await asyncio.to_thread(_read_page, deps.feed, session_uuid, conv, group, claimed, hold_back)
        if page.reset:
            result.changed = await _restart_after_rewrite(deps, group)
            return result
        by_id = {t.row_id: t for t in outcome.rows}
        for row in group:
            fields = _fields_of(row, by_id[row["id"]], page)
            if fields:
                await asyncio.to_thread(deps.store.update, row["id"], **fields)
                result.changed = True
                result.switched = result.switched or by_id[row["id"]].conv != conv
        claimed = frozenset(await asyncio.to_thread(deps.store.claimed_events, session_uuid))
        if page.at_end or page.end <= min(int(r["after"] or 0) for r in group):
            fresh = [r for r in await _matchable_rows(deps.store, session_uuid) if r["conv"] == conv]
            result.changed = await _settle_offers(deps.store, fresh, page.at_end) or result.changed
            result.at_end = page.at_end
            return result
    return result


async def _fill_conversations(deps: Deps, session_uuid: str, rows: Sequence[Row]) -> bool:
    blank = [r for r in rows if r["conv"] is None]
    if not blank:
        return False
    conv = await asyncio.to_thread(deps.feed.current_conv, session_uuid)
    if conv is None:
        return False
    for row in blank:
        await asyncio.to_thread(deps.store.update, row["id"], conv=conv, after=0, after_serial=None)
    return True


async def reconcile(deps: Deps, session_uuid: str) -> bool:
    async with deps.lock_for(session_uuid):
        changed = await _reconcile_locked(deps, session_uuid)
    if changed:
        deps.notify(session_uuid)
    return changed


async def _reconcile_locked(deps: Deps, session_uuid: str) -> bool:
    changed = False
    try:
        changed = await _retire_replacements(deps, session_uuid)
        finished: set = set()
        for _ in range(MAX_HOPS):
            rows = await asyncio.to_thread(deps.store.for_session, session_uuid, states.FOLLOWED)
            changed = await _fill_conversations(deps, session_uuid, rows) or changed
            rows = await _matchable_rows(deps.store, session_uuid)
            convs: List[str] = list(dict.fromkeys(r["conv"] for r in rows if r["conv"]))
            if not convs:
                break
            claimed = frozenset(await asyncio.to_thread(deps.store.claimed_events, session_uuid))
            hopped = False
            for conv in convs:
                result = await _reconcile_group(deps, session_uuid, conv, claimed)
                changed, hopped = changed or result.changed, hopped or result.switched
                if result.at_end:
                    finished.add(conv)
            followed = await _follow_conversation(deps, session_uuid, finished)
            changed = changed or followed
            if not (hopped or followed):
                break
    except OSError as exc:
        log.warning("session_chat_reconcile_unreadable", session_uuid=session_uuid, error_type=type(exc).__name__)
    return changed


async def _follow_conversation(deps: Deps, session_uuid: str, finished: set) -> bool:
    current = await asyncio.to_thread(deps.feed.current_conv, session_uuid)
    if current is None:
        return False
    changed = False
    for row in await asyncio.to_thread(deps.store.for_session, session_uuid, states.UNBOUND):
        if not row["conv"] or row["conv"] == current or row["conv"] not in finished or row["reason"] == REASON_LEFT:
            continue
        if row["state"] == states.HELD_BY_CLAUDE:
            fields: Dict[str, Any] = {"state": states.UNCERTAIN, "reason": REASON_CONVERSATION_CHANGED, "stop_kind": STOP_UNKNOWN, "offer": None}
        else:
            fields = {"conv": current, "after": 0, "after_serial": None, "post_mark": 0}
        await asyncio.to_thread(deps.store.update, row["id"], **fields)
        changed = True
    return changed


def _old_text_recorded(deps: Deps, session_uuid: str, old: Row, claimed: frozenset) -> bool:
    tracked = replace(tracked_of(old), state=states.UNCERTAIN)
    after, serial = tracked.after, old["after_serial"]
    for _ in range(MAX_PAGES):
        page = deps.feed.read(session_uuid, old["conv"], after, serial)
        if page.reset:
            return False
        moved = matcher.advance([tracked], page.events, lambda e: deps.feed.text_of(session_uuid, e), claimed).rows[0]
        if moved.state in (states.DELIVERED, states.HELD_BY_CLAUDE):
            return True
        if page.at_end or page.end <= after:
            return False
        after, serial = page.end, page.serial
    return False


async def _retire_replacements(deps: Deps, session_uuid: str) -> bool:
    changed = False
    claimed = frozenset(await asyncio.to_thread(deps.store.claimed_events, session_uuid))
    for fresh in await asyncio.to_thread(deps.store.pending, session_uuid):
        old = await asyncio.to_thread(deps.store.get, fresh["replaces"]) if fresh["replaces"] else None
        if old is None or old["state"] != states.SUPERSEDED or not old["conv"]:
            continue
        if await asyncio.to_thread(_old_text_recorded, deps, session_uuid, old, claimed):
            moved = await asyncio.to_thread(deps.store.set_status, [fresh["id"]], states.SUPERSEDED, reason=REASON_SENT_BY_OWNER,
                                            only_from=(states.QUEUED,))
            changed = changed or bool(moved)
    return changed


async def mark_session_lost(deps: Deps, session_uuid: str, reason: str) -> bool:
    async with deps.lock_for(session_uuid):
        rows = [r for r in await asyncio.to_thread(deps.store.for_session, session_uuid, IN_FLIGHT)]
        for row in rows:
            await asyncio.to_thread(deps.store.update, row["id"], state=states.UNCERTAIN, reason=reason, stop_kind=STOP_UNKNOWN, offer=None)
    if rows:
        deps.notify(session_uuid)
    return bool(rows)
