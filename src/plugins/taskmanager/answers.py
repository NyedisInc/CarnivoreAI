
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.plugins.taskmanager import rich_ask
from src.plugins.taskmanager.rich_ask import MULTI, RANK, SINGLE, YES_NO
from src.plugins.taskmanager.rules import TaskManagerAnswerInvalid, TaskManagerInvalid
from src.plugins.sdk.owner_text import owner_text
from src.plugins.sdk.visible_text import TextRefused

MAX_NOTE = 500
MAX_OTHER = 500
ANSWERS_TO = "answers_to"
SOURCE = "source"
EXTRA = "_extra"
MAX_EXTRA = 4000
MAX_FILES = 5


def _clean(value: Any, qid: str, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise TaskManagerAnswerInvalid(f"question {qid}: {label} must be text", qid)
    try:
        value = owner_text(value).strip()
    except TextRefused as exc:
        raise TaskManagerAnswerInvalid(f"question {qid}: {label} {exc}", qid) from exc
    if len(value) > limit:
        raise TaskManagerAnswerInvalid(f"question {qid}: {label} is over {limit} characters", qid)
    return value


def _ids(value: Any, qid: str, label: str, valid: Sequence[str]) -> List[str]:
    if not isinstance(value, list) or len(set(value)) != len(value) or any(v not in valid for v in value):
        raise TaskManagerAnswerInvalid(f"question {qid}: {label} must list known option ids once each", qid)
    return list(value)


def _one(question: Mapping[str, Any], raw: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    qid, kind = question["id"], question["type"]
    options = {o["id"]: o["label"] for o in question.get("options", [])}
    out: Dict[str, Any]
    if kind == YES_NO:
        if raw.get("value") is None:
            return None
        if not isinstance(raw["value"], bool):
            raise TaskManagerAnswerInvalid(f"question {qid}: value must be true or false", qid)
        pair = question.get("labels") or ["yes", "no"]
        out = {"value": raw["value"], "label": pair[0] if raw["value"] else pair[1]}
    elif kind == SINGLE:
        choice, other = raw.get("choice"), raw.get("other")
        if choice is not None:
            if choice not in options:
                raise TaskManagerAnswerInvalid(f"question {qid}: choice must be a known option id", qid)
            out = {"choice": choice, "label": options[choice]}
        elif other:
            if not question.get("other"):
                raise TaskManagerAnswerInvalid(f"question {qid}: has no other box", qid)
            out = {"choice": None, "other": _clean(other, qid, "other", MAX_OTHER)}
        else:
            return None
    elif kind == MULTI:
        picks = _ids(raw.get("choices", []), qid, "choices", list(options))
        other = _clean(raw["other"], qid, "other", MAX_OTHER) if raw.get("other") else ""
        if other and not question.get("other"):
            raise TaskManagerAnswerInvalid(f"question {qid}: has no other box", qid)
        if not picks and not other:
            return None
        for name, bad in (("min", len(picks) < question.get("min", 0)), ("max", len(picks) > question.get("max", len(options)))):
            if bad:
                raise TaskManagerAnswerInvalid(f"question {qid}: pick {'at least' if name == 'min' else 'at most'} {question[name]}", qid)
        out = {"choices": picks, "labels": [options[p] for p in picks], **({"other": other} if other else {})}
    elif kind == RANK:
        if raw.get("order") is None:
            return None
        order = _ids(raw["order"], qid, "order", list(options))
        if len(order) != len(options):
            raise TaskManagerAnswerInvalid(f"question {qid}: order must rank every option", qid)
        out = {"order": order, "labels": [options[o] for o in order]}
    elif kind == rich_ask.DATETIME:
        out = _when(raw, qid)
        if out is None:
            return None
    else:
        text = _clean(raw["text"], qid, "text", question.get("max_length", rich_ask.TEXT_LIMITS[kind])) if raw.get("text") is not None else ""
        if not text:
            return None
        out = {"text": text}
    return out


def _when(raw: Mapping[str, Any], qid: str) -> Optional[Dict[str, Any]]:
    text = _clean(raw["text"], qid, "time", rich_ask.MAX_DATETIME) if raw.get("text") is not None else ""
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise TaskManagerAnswerInvalid(f"question {qid}: the time must be ISO 8601 with a UTC offset", qid, "time") from None
    if moment.tzinfo is None:
        raise TaskManagerAnswerInvalid(f"question {qid}: the time needs a UTC offset", qid, "time_offset")
    return {"text": text}


def _recommended(question: Mapping[str, Any], answer: Mapping[str, Any]) -> Optional[bool]:
    kind, recommend = question["type"], question.get("recommend")
    if kind == SINGLE:
        picked = [o["id"] for o in question["options"] if o.get("recommended")]
        return None if not picked else answer.get("choice") == picked[0]
    if kind == MULTI:
        picked = [o["id"] for o in question["options"] if o.get("recommended")]
        return None if not picked else sorted(answer.get("choices", [])) == sorted(picked) and not answer.get("other")
    if not recommend:
        return None
    if kind == YES_NO:
        return answer.get("value") == recommend["value"]
    if kind == RANK:
        return answer.get("order") == recommend["order"]
    return answer.get("text") == recommend.get("text")


def validate(questions: Sequence[Mapping[str, Any]], answers: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(answers, Mapping):
        raise TaskManagerInvalid("answers must be an object keyed by question id")
    extra, extra_files = _extra(answers.get(EXTRA))
    answers = {k: v for k, v in answers.items() if k != EXTRA}
    known = {q["id"] for q in questions}
    unknown = sorted(set(answers) - known)
    if unknown:
        raise TaskManagerInvalid(f"no such question: {', '.join(unknown)}")
    out: Dict[str, Dict[str, Any]] = {}
    missing: List[str] = []
    for question in questions:
        raw = answers.get(question["id"])
        if raw is not None and not isinstance(raw, Mapping):
            raise TaskManagerAnswerInvalid(f"question {question['id']}: the answer must be an object", question["id"])
        raw = raw or {}
        note = _clean(raw["note"], question["id"], "note", MAX_NOTE) if raw.get("note") is not None else ""
        attached = _files(raw.get("files"), question["id"])
        deliberate = raw.get("skipped") is True
        answer = None if deliberate else _one(question, raw)
        if answer is None:
            if question.get("required", True) and not deliberate:
                missing.append(question["id"])
                continue
            answer = {"skipped": True}
            if deliberate and raw.get("dismissed") is True:
                answer["dismissed"] = True
        else:
            verdict = _recommended(question, answer)
            if verdict is not None:
                answer["recommended"] = verdict
        if note:
            answer["note"] = note
        if attached:
            answer["files"] = attached
        out[question["id"]] = {**answer, "prompt": question["prompt"]}
    if missing:
        raise TaskManagerInvalid(f"required questions left unanswered: {', '.join(missing)}")
    if extra or extra_files:
        out[EXTRA] = {"text": extra, **({"files": extra_files} if extra_files else {})}
    return out


def _files(raw: Any, qid: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(p, str) and p.startswith("/") for p in raw):
        raise TaskManagerAnswerInvalid(f"question {qid}: files must be a list of absolute paths", qid)
    if len(raw) > MAX_FILES:
        raise TaskManagerAnswerInvalid(f"question {qid}: at most {MAX_FILES} files", qid)
    return list(raw)


def _extra(raw: Any) -> Tuple[str, List[str]]:
    if raw is None:
        return "", []
    if not isinstance(raw, Mapping) or not isinstance(raw.get("text", ""), str):
        raise TaskManagerInvalid(f"{EXTRA} must be {{text}}")
    text = raw.get("text", "").strip()
    if len(text) > MAX_EXTRA:
        raise TaskManagerInvalid(f"{EXTRA}: over {MAX_EXTRA} characters")
    return text, _files(raw.get("files"), EXTRA)


def _words(answer: Mapping[str, Any]) -> str:
    if answer.get("skipped"):
        return "dismissed" if answer.get("dismissed") else "skipped"
    if "order" in answer:
        return " > ".join(answer["labels"])
    parts: List[str] = []
    if "labels" in answer and "order" not in answer:
        parts.extend(answer["labels"])
    elif "label" in answer:
        parts.append(answer["label"])
    if "text" in answer:
        parts.append(answer["text"])
    if answer.get("other"):
        parts.append(f"other: {answer['other']}")
    return ", ".join(parts)


def extra_line(extra: Mapping[str, Any]) -> str:
    return f"anything else: {extra['text']}" + "".join(f"; file: {path}" for path in extra.get("files", []))


def text_of(questions: Sequence[Mapping[str, Any]], answers: Mapping[str, Mapping[str, Any]]) -> str:
    lines = [f"answers to {len(questions)} question{'' if len(questions) == 1 else 's'}:"]
    for number, question in enumerate(questions, 1):
        answer = answers[question["id"]]
        line = f"{number}. {question['prompt']} {_words(answer)}"
        if answer.get("recommended") is True:
            line += " (recommended)"
        elif answer.get("recommended") is False:
            line += " (not the recommendation)"
        if answer.get("note"):
            line += f"; note: {answer['note']}"
        for path in answer.get("files", []):
            line += f"; file: {path}"
        lines.append(line)
    if answers.get(EXTRA):
        lines.append(extra_line(answers[EXTRA]))
    return "\n".join(lines)


def lines_of(answers: Mapping[str, Mapping[str, Any]]) -> List[str]:
    questions = [(qid, a) for qid, a in answers.items() if qid != EXTRA]
    lines = [f"{n}. {a.get('prompt', qid)}: {_words(a)}" for n, (qid, a) in enumerate(questions, 1)]
    if answers.get(EXTRA):
        lines.append(extra_line(answers[EXTRA]))
    return lines


def dump(question_id: int, answers: Mapping[str, Any], source: str = "") -> str:
    body = {"v": rich_ask.VERSION, ANSWERS_TO: question_id, "answers": answers, **({SOURCE: source} if source else {})}
    return json.dumps(body, ensure_ascii=False)


def wire(raw: str) -> Optional[Dict[str, Any]]:
    if not raw or not raw.startswith(rich_ask.ANSWERS_TO_PREFIX):
        return None
    try:
        data = json.loads(raw)
        if data.get("freeform"):
            return {ANSWERS_TO: int(data[ANSWERS_TO]), "freeform": True}
        return {ANSWERS_TO: int(data[ANSWERS_TO]), "answers": dict(data["answers"]), **({SOURCE: str(data[SOURCE])} if data.get(SOURCE) else {})}
    except (ValueError, KeyError, TypeError):
        return None


__all__ = ["ANSWERS_TO", "EXTRA", "MAX_FILES", "SOURCE", "dump", "extra_line", "lines_of", "text_of", "validate", "wire"]
