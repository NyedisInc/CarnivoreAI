
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from src.plugins.taskmanager import rich_ask

CATEGORY = "wait_stuck"
CHOICE_ID, UNTIL_CHOICE, TIME_ID = "q1", "until", "q2"
TIME_RULE: Dict[str, Any] = {rich_ask.REQUIRED_WHEN: {"question": CHOICE_ID, "choice": UNTIL_CHOICE}, rich_ask.FUTURE: True}


def upgrade(form: Sequence[Mapping[str, Any]], category: str) -> List[Dict[str, Any]]:
    out = [dict(q) for q in form]
    if category != CATEGORY:
        return out
    choice = next((q for q in out if q.get("id") == CHOICE_ID and q.get("type") == rich_ask.SINGLE), None)
    if choice is None or UNTIL_CHOICE not in [o.get("id") for o in choice.get("options", [])]:
        return out
    for question in out:
        if question.get("id") == TIME_ID and question.get("type") == rich_ask.DATETIME:
            for key, value in TIME_RULE.items():
                question.setdefault(key, value)
    return out
