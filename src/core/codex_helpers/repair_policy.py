
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from src.core.codex_helpers import constants as K

REASON_ALLOWED = "allowed"
REASON_FAILED_RECENTLY = "failed_recently"
REASON_TOO_SOON = "too_soon"
REASON_CAP = "cap"
REASON_GAVE_UP = "gave_up"


@dataclass(frozen=True)
class Decision:

    allowed: bool
    reason: str
    did_not_hold: bool


def recently_repaired(attempts: List[dict], now: float) -> bool:
    return any(a.get("outcome") == K.REPAIR_REPAIRED and now - float(a.get("at", 0.0)) <= K.REPAIR_HOLD_WINDOW_SECONDS
               for a in attempts)


def _streak(attempts: List[dict]) -> int:
    run = 0
    for entry in reversed(attempts):
        if entry.get("outcome") != K.REPAIR_REPAIRED:
            break
        run += 1
        if not entry.get("did_not_hold"):
            break
    return run


def decide(attempts: List[dict], now: float, ident: Optional[list] = None) -> Decision:
    held = recently_repaired(attempts, now)
    changed = bool(attempts and ident is not None and attempts[-1].get("ident") not in (None, list(ident)))
    if not changed and _streak(attempts) >= K.REPAIR_GIVE_UP_STREAK:
        return Decision(False, REASON_GAVE_UP, held)
    recent = [a for a in attempts if now - float(a.get("at", 0.0)) <= K.REPAIR_WINDOW_SECONDS]
    if any(a.get("outcome") == K.REPAIR_FAILED for a in recent):
        return Decision(False, REASON_FAILED_RECENTLY, held)
    if len(recent) >= K.REPAIR_MAX_PER_WINDOW:
        return Decision(False, REASON_CAP, held)
    if recent and now - max(float(a.get("at", 0.0)) for a in recent) < K.REPAIR_MIN_GAP_SECONDS:
        return Decision(False, REASON_TOO_SOON, held)
    return Decision(True, REASON_ALLOWED, held)
