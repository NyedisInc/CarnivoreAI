
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache
from typing import AbstractSet, Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from src.core.session_chat import states
from src.core.timeline import prompts
from src.core.timeline.model import THREAD_MAIN, Kind, TimelineEvent

OP_ENQUEUE, OP_POP_ALL = "enqueue", "popAll"
HOW_CONTINUED: str = "continued"

REASON_TURN_ENDED: str = "turn_ended_without_record"
REASON_PULLED_BACK: str = "queue_pulled_back"

TextOf = Callable[[TimelineEvent], Optional[str]]


def canon(text: str) -> str:
    return text.replace("\t", "    ").replace("\r\n", "\n\n").replace("\r", "\n").rstrip()


@dataclass(frozen=True)
class Tracked:

    row_id: str
    state: str
    body: str
    conv: Optional[str]
    after: int
    ids: FrozenSet[str] = frozenset()
    queue_event: Optional[str] = None
    bound_event: Optional[str] = None
    bound_offset: Optional[int] = None
    turn: Optional[int] = None
    reason: Optional[str] = None
    judge_after: int = 0
    min_t: Optional[float] = None


@dataclass(frozen=True)
class Outcome:

    rows: Tuple[Tracked, ...]
    changed: FrozenSet[str]


def _is_candidate(event: TimelineEvent) -> bool:
    if event.kind is Kind.PROMPT:
        return event.data.get("plain") is True
    if event.kind is Kind.QUEUE:
        return event.data.get("op") == OP_ENQUEUE and event.data.get("plain") is True
    return False


def _record_ids(event: TimelineEvent) -> FrozenSet[str]:
    return frozenset(str(event.data[key]) for key in ("command_uuid", "delivery_id") if event.data.get(key))


def _text_equals(event: TimelineEvent, row: Tracked, text_of: TextOf, memo: Dict[str, Optional[str]]) -> bool:
    if event.id not in memo:
        raw = text_of(event)
        memo[event.id] = None if raw is None else canon(prompts.unwrap_pasted(raw)[0])
    seen = memo[event.id]
    return seen is not None and seen == row.body


@lru_cache(maxsize=4096)
def _epoch(stamp: str) -> Optional[float]:
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return None


def _written_after(row: Tracked, event: TimelineEvent) -> bool:
    if row.min_t is None or event.t is None:
        return True
    stamp = _epoch(event.t)
    return stamp is None or stamp >= row.min_t


def _counts(row: Tracked, event: TimelineEvent) -> bool:
    return (event.thread == THREAD_MAIN and event.pos.conv == row.conv and event.pos.offset > row.after
            and _written_after(row, event))


def _pick(rows: Sequence[Tracked], wanted: Iterable[str], event: TimelineEvent, text_of: TextOf, memo: Dict[str, Optional[str]],
          claimed: AbstractSet[str], by_id: bool) -> Optional[Tracked]:
    if event.id in claimed:
        return None
    ids = _record_ids(event)
    allowed = tuple(wanted)
    for row in rows:
        if row.state not in allowed or not _counts(row, event):
            continue
        if (by_id and ids & row.ids) or (_is_candidate(event) and _text_equals(event, row, text_of, memo)):
            return row
    return None


def _bound(row: Tracked, event: TimelineEvent, state: str) -> Tracked:
    return replace(row, state=state, bound_event=event.id if state == states.DELIVERED else row.bound_event,
                   queue_event=event.id if state == states.HELD_BY_CLAUDE else row.queue_event,
                   bound_offset=event.pos.offset, turn=event.turn if state == states.DELIVERED else row.turn, reason=None)


PROMPT_ORDER: Tuple[str, ...] = (states.HELD_BY_CLAUDE, states.SENDING, states.SUBMITTED, states.UNCERTAIN)
ENQUEUE_ORDER: Tuple[str, ...] = (states.SENDING, states.SUBMITTED, states.UNCERTAIN)
LOOKING: FrozenSet[str] = frozenset({states.SENDING, states.SUBMITTED})


def _bind_in_order(rows: List[Tracked], order: Tuple[str, ...], event: TimelineEvent, text_of: TextOf, memo: Dict[str, Optional[str]],
                   claimed: Set[str], by_id: bool, hold_back: AbstractSet[str]) -> Optional[Tracked]:
    looking = {r.body for r in rows if r.state in LOOKING} | set(hold_back)
    for wanted in order:
        found = _pick(rows, (wanted,), event, text_of, memo, claimed, by_id)
        if found is None:
            continue
        return None if wanted == states.UNCERTAIN and found.body in looking else found
    return None


def _on_prompt(rows: List[Tracked], event: TimelineEvent, text_of: TextOf, memo: Dict[str, Optional[str]], claimed: Set[str],
               hold_back: AbstractSet[str]) -> None:
    found = _bind_in_order(rows, PROMPT_ORDER, event, text_of, memo, claimed, False, hold_back)
    if found is not None:
        _replace(rows, found, _bound(found, event, states.DELIVERED))
        claimed.add(event.id)


def _on_enqueue(rows: List[Tracked], event: TimelineEvent, text_of: TextOf, memo: Dict[str, Optional[str]], claimed: Set[str],
                hold_back: AbstractSet[str]) -> None:
    found = _bind_in_order(rows, ENQUEUE_ORDER, event, text_of, memo, claimed, True, hold_back)
    if found is not None:
        _replace(rows, found, _bound(found, event, states.HELD_BY_CLAUDE))
        claimed.add(event.id)


def _replace(rows: List[Tracked], old: Tracked, new: Tracked) -> None:
    rows[rows.index(old)] = new


def _on_switch(rows: List[Tracked], event: TimelineEvent) -> None:
    if event.data.get("how") != HOW_CONTINUED or not event.data.get("to_conv"):
        return
    for row in list(rows):
        if row.conv == event.pos.conv and row.state in states.FOLLOWED:
            _replace(rows, row, replace(row, conv=str(event.data["to_conv"]), after=0, judge_after=0,
                                      bound_offset=0 if row.bound_offset else None, turn=None))


def _same_turn(row: Tracked, event: TimelineEvent) -> bool:
    if row.turn is not None:
        return event.turn == row.turn and event.pos.offset > (row.bound_offset or 0)
    return event.pos.offset > (row.bound_offset or 0)


def _on_reply(rows: List[Tracked], event: TimelineEvent) -> None:
    for row in list(rows):
        if row.state == states.DELIVERED and _counts(row, event) and _same_turn(row, event):
            _replace(rows, row, replace(row, state=states.READ))


def _on_turn_end(rows: List[Tracked], event: TimelineEvent) -> None:
    for row in list(rows):
        if not _counts(row, event):
            continue
        if row.state in (states.DELIVERED, states.READ) and _same_turn(row, event):
            _replace(rows, row, replace(row, state=states.ANSWERED))
        elif row.state == states.SUBMITTED and event.pos.offset > row.judge_after:
            _replace(rows, row, replace(row, state=states.UNCERTAIN, reason=REASON_TURN_ENDED))


def _on_queue(rows: List[Tracked], event: TimelineEvent, text_of: TextOf, memo: Dict[str, Optional[str]], claimed: Set[str],
              hold_back: AbstractSet[str]) -> None:
    op = event.data.get("op")
    if op == OP_ENQUEUE:
        if _is_candidate(event) or _record_ids(event):
            _on_enqueue(rows, event, text_of, memo, claimed, hold_back)
    elif op == OP_POP_ALL:
        for row in list(rows):
            if row.state == states.HELD_BY_CLAUDE and _counts(row, event):
                _replace(rows, row, replace(row, state=states.UNCERTAIN, reason=REASON_PULLED_BACK))


def advance(rows: Sequence[Tracked], events: Sequence[TimelineEvent], text_of: TextOf, claimed: AbstractSet[str] = frozenset(),
            hold_back: AbstractSet[str] = frozenset()) -> Outcome:
    work: List[Tracked] = list(rows)
    seen_claims: Set[str] = set(claimed)
    memo: Dict[str, Optional[str]] = {}
    for event in events:
        followed = [r for r in work if r.state in states.MATCHABLE]
        if not followed:
            break
        if event.kind is Kind.CONVERSATION_SWITCH:
            _on_switch(work, event)
        elif event.kind is Kind.PROMPT and _is_candidate(event):
            _on_prompt(work, event, text_of, memo, seen_claims, hold_back)
        elif event.kind is Kind.QUEUE:
            _on_queue(work, event, text_of, memo, seen_claims, hold_back)
        elif event.kind is Kind.REPLY:
            _on_reply(work, event)
        elif event.kind is Kind.TURN_END and event.thread == THREAD_MAIN:
            _on_turn_end(work, event)
    changed = frozenset(new.row_id for old, new in zip(rows, work) if old != new)
    return Outcome(rows=tuple(work), changed=changed)
