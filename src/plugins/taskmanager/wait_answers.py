
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.plugins.taskmanager import waits
from src.plugins.taskmanager.rules import TaskManagerInvalid

KEY = "wait_answers"
SOURCE = "source"
CALLBACK = "callback"
RESULTS = (waits.CLEARED, waits.FAILED, waits.SKIPPED)
ALONE = (f"a question with {KEY} must be the only question in its task_manager_ask: the callback answers the whole form, "
         "so a sibling question would be left unanswered; ask the others in a separate task_manager_ask")


def clean(raw: Any, qid: str, options: Sequence[Mapping[str, Any]]) -> Dict[str, str]:
    if not isinstance(raw, Mapping) or not raw:
        raise TaskManagerInvalid(f"question {qid}: {KEY} must be an object like {{\"cleared\": <option id>}} (an object with at least one result)")
    known = [o["id"] for o in options]
    out: Dict[str, str] = {}
    for result, option in raw.items():
        if result not in RESULTS:
            raise TaskManagerInvalid(f"question {qid}: {KEY} has no result {result!r}; use {', '.join(RESULTS)}")
        if option not in known:
            raise TaskManagerInvalid(f"question {qid}: {KEY} maps {result} to {option!r}, which is not one of its options ({', '.join(known)})")
        out[result] = option
    return out


def require_alone(questions: Sequence[Mapping[str, Any]]) -> None:
    if len(questions) > 1:
        for question in questions:
            if question.get(KEY):
                raise TaskManagerInvalid(f"question {question['id']}: {ALONE}")


def pick(form: Sequence[Mapping[str, Any]], result: str) -> Optional[Tuple[str, str]]:
    for question in form:
        option = (question.get(KEY) or {}).get(result)
        if option is not None:
            return question["id"], option
    return None


def callback_answers(form: List[Mapping[str, Any]], result: str) -> Optional[Dict[str, Dict[str, Any]]]:
    picked = pick(form, result)
    return None if picked is None else {picked[0]: {"choice": picked[1]}}
