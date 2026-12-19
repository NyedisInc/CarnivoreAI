
from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.core.timeline.step_kinds import PEER_OBJECT_KEYS, TARGET_TEXT_KEYS
from src.core.timeline.step_text import TARGET_REDACT_CHARS, clean, field_context

PEERS_REDACTED: int = 3
QUESTIONS_KEPT: int = 8
QUESTION_TEXT_CHARS: int = 300


def _safe(value: Any, key: str) -> Any:
    if not isinstance(value, str):
        return value
    return clean(value, TARGET_REDACT_CHARS, field_context(key, value))[0]


def _peer_view(peer: Any) -> Any:
    if isinstance(peer, dict):
        return {k: _safe(peer[k], k) for k in PEER_OBJECT_KEYS if k in peer}
    return _safe(peer, "to")


def _peers_view(peers: List[Any]) -> List[Any]:
    return [*(_peer_view(p) for p in peers[:PEERS_REDACTED]), *peers[PEERS_REDACTED:]]


def _question_view(questions: Any) -> Any:
    first = questions[0] if isinstance(questions, list) and questions else None
    if isinstance(first, dict) and isinstance(first.get("question"), str):
        return [{"question": _safe(first["question"], "question")}]
    return []


def _shown(value: Any, key: str) -> Optional[str]:
    if isinstance(value, list) and all(isinstance(one, str) for one in value):
        value = ", ".join(value)
    if not isinstance(value, str):
        return None
    one = " ".join(_safe(value, key).split())
    return one if len(one) <= QUESTION_TEXT_CHARS else one[:QUESTION_TEXT_CHARS - 1] + "\u2026"


def question_list(tool_input: Any, tool_use_result: Any) -> List[Dict[str, Any]]:
    asked = tool_input.get("questions") if isinstance(tool_input, dict) else None
    answers = tool_use_result.get("answers") if isinstance(tool_use_result, dict) else None
    shown: List[Dict[str, Any]] = []
    for entry in asked[:QUESTIONS_KEPT] if isinstance(asked, list) else []:
        text = entry.get("question") if isinstance(entry, dict) else None
        if not isinstance(text, str):
            continue
        said = answers.get(text) if isinstance(answers, dict) else None
        shown.append({"header": _shown(entry.get("header"), "header"), "question": _shown(text, "question"), "answer": _shown(said, "answer")})
    return shown


def target_view(tool_input: Any) -> Any:
    if not isinstance(tool_input, dict):
        return tool_input
    view: Dict[str, Any] = {}
    for key in TARGET_TEXT_KEYS:
        if key not in tool_input:
            continue
        value = tool_input[key]
        view[key] = _peers_view(value) if key == "to" and isinstance(value, list) else _safe(value, key)
    if "questions" in tool_input:
        view["questions"] = _question_view(tool_input["questions"])
    if isinstance(tool_input.get("todos"), list):
        view["todos"] = tool_input["todos"]
    return view
