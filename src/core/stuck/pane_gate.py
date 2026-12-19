
from __future__ import annotations

from typing import Any

from src.core.attention.background_claims import standing_background_claims
from src.core.background_work.measured import STATE_NONE


def pane_may_be_judged(evidence: Any) -> bool:
    facts = getattr(evidence, "transcript", None)
    tally = getattr(evidence, "subagents", None)
    measure = getattr(evidence, "background_process", None)
    if facts is None or tally is None or measure is None:
        return False
    if getattr(tally, "running", None) != 0 or getattr(measure, "state", None) != STATE_NONE:
        return False
    if any(getattr(facts, name, 0) for name in ("open_async_agents", "open_background_tasks", "open_workflows",
                                                 "pending_background_agents", "queued_reinvoke")):
        return False
    parked = getattr(evidence, "parked_work", None)
    if parked is not None and getattr(parked, "is_live", False):
        return False
    return not standing_background_claims(evidence) and not getattr(evidence, "background_open", None)
