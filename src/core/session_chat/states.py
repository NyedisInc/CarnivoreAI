
from __future__ import annotations

from typing import FrozenSet, Mapping, Tuple

QUEUED: str = "queued"
SENDING: str = "sending"
SUBMITTED: str = "submitted"
HELD_BY_CLAUDE: str = "held_by_claude"
DELIVERED: str = "delivered"
READ: str = "read"
ANSWERED: str = "answered"
RETURNED_TO_BOX: str = "returned_to_box"
UNCERTAIN: str = "uncertain"
FAILED: str = "failed"
SUPERSEDED: str = "superseded"

ALL_STATES: Tuple[str, ...] = (QUEUED, SENDING, SUBMITTED, HELD_BY_CLAUDE, DELIVERED, READ, ANSWERED, RETURNED_TO_BOX,
                               UNCERTAIN, FAILED, SUPERSEDED)
PENDING: Tuple[str, ...] = (QUEUED,)
FOLLOWED: FrozenSet[str] = frozenset({SUBMITTED, HELD_BY_CLAUDE, DELIVERED, READ, UNCERTAIN})
MATCHABLE: FrozenSet[str] = FOLLOWED | {SENDING}
FINAL: FrozenSet[str] = frozenset({ANSWERED, RETURNED_TO_BOX, FAILED, SUPERSEDED})
UNBOUND: FrozenSet[str] = frozenset({SUBMITTED, HELD_BY_CLAUDE, UNCERTAIN})
RESEND_FROM: FrozenSet[str] = frozenset({UNCERTAIN, FAILED})

_RANK: Mapping[str, int] = {SUBMITTED: 1, HELD_BY_CLAUDE: 2, DELIVERED: 3, READ: 4, ANSWERED: 5}
_MATCHER_MOVES: FrozenSet[Tuple[str, str]] = frozenset({
    (SENDING, DELIVERED), (SENDING, HELD_BY_CLAUDE), (SUBMITTED, UNCERTAIN), (HELD_BY_CLAUDE, UNCERTAIN), (UNCERTAIN, HELD_BY_CLAUDE), (UNCERTAIN, DELIVERED)})


def may_move(source: str, target: str) -> bool:
    if (source, target) in _MATCHER_MOVES:
        return True
    return source in _RANK and target in _RANK and _RANK[target] > _RANK[source]
