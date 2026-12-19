
from __future__ import annotations

import json
import sqlite3
from typing import List, Sequence, Set

from src.plugins.taskmanager.cards import flow, policy, projection, reads
from src.plugins.sdk.cards import CardRefused

MAX_AFTER = 20


def _reaches(conn: sqlite3.Connection, start: Sequence[int], target: int) -> bool:
    seen: Set[int] = set()
    stack: List[int] = list(start)
    while stack:
        card = stack.pop()
        if card == target:
            return True
        if card in seen:
            continue
        seen.add(card)
        row = conn.execute("SELECT card_after FROM work_items WHERE id = ? AND deleted = 0", (card,)).fetchone()
        if row is not None:
            stack.extend(int(i) for i in json.loads(row["card_after"] or "[]"))
    return False


def set_after(conn: sqlite3.Connection, card_id: int, *, ids: Sequence[int], by: str, now: float) -> flow.FlowResult:
    row = flow._row(conn, card_id)
    wanted = sorted({int(i) for i in ids})
    if len(wanted) > MAX_AFTER:
        raise CardRefused("bad_card", f"a card waits on at most {MAX_AFTER} cards")
    if card_id in wanted:
        raise CardRefused("bad_card", "a card cannot wait on itself")
    for other in wanted:
        if reads.one(conn, other) is None:
            raise CardRefused("bad_card", f"#{other} is no live card")
        if _reaches(conn, [other], card_id):
            raise CardRefused("cycle", f"#{other} already waits on #{card_id} (directly or through other cards); a card cannot wait on a card that waits on it")
    was_blocked = bool(projection.waits_on(row))
    flow._set(conn, card_id, {"card_after": json.dumps(wanted)})
    detail = ("waits on " + ", ".join(f"#{i}" for i in wanted)) if wanted else "waits on no other card"
    flow._event(conn, card_id, "noted", list_key=row["list_key"], by=by, now=now, detail=detail)
    flow._touch(conn, card_id, by, now, mark=False)
    if was_blocked and projection.dealable(flow._row(conn, card_id)):
        policy.request_deal(conn, row["list_key"], "unblocked", card_id, now)
    return flow._done(conn, card_id, [])
