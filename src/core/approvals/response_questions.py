
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import structlog

from src.core.approvals.ask_questions import locate_ask_path
from src.core.approvals.bounds import fit_text
from src.core.attention.evidence import FAMILY_CLAUDE, FAMILY_CODEX, STATE_BUSY, STATE_DONE_IDLE
from src.core.attention.startup_screen import shown_screen
from src.core.byoai import decide as byoai_decide, gateway, registry
from src.core.byoai.contracts import ByoaiError, CAP_DECIDE, NotConfigured
from src.core.timers.redact import redact

logger = structlog.get_logger()

SOURCE_RESPONSE_QUESTION: str = "response_question"

FEATURE_ID: str = "attention.response_question"
FEATURE_GROUP: str = "attention"
LABEL_KEY: str = "ai.feature.attention_response_question"
DESCRIPTION_KEY: str = "ai.feature.attention_response_question.description"

TRANSCRIPT_TAIL_BYTES: int = 128 * 1024
CLASSIFY_INPUT_MAX_CHARS: int = 3000
QUESTION_EXCERPT_MAX_CHARS: int = 700
BODY_MAX_CHARS: int = 4000
MIN_RESPONSE_CHARS: int = 12
DECIDE_TIMEOUT_SECONDS: float = 6.0
MIN_CONFIDENCE: float = 0.80
MIN_MANUAL_ACTION_CONFIDENCE: float = 0.88
MAX_ACTIVE: int = 128
MAX_HISTORY: int = 512

VALID_KINDS: Tuple[str, ...] = ("question", "decision", "manual_action")

DECIDE_QUESTIONS: Dict[str, Dict[str, Any]] = {
    "waiting_on_human": byoai_decide.yes_no(
        "Is the agent explicitly paused mid-task and blocked waiting on the HUMAN USER to reply right now with an "
        "answer, a decision, missing info, or confirmation of a prerequisite step before the agent can continue? "
        "Answer false if the agent finished its work and is only explaining how the user can use, test, open, or "
        "click through the result ('go into the app and...', 'close that banner and click...'), is only giving a "
        "status update, is offering optional follow-ups ('let me know if you want...', 'if any account gives you "
        "static...'), OR is waiting on another AI agent, peer session, subagent, automated judge/audit, build, "
        "deploy, or background job rather than the human."
    ),
    "kind": byoai_decide.choice(
        ["question", "decision", "manual_action", "none"],
        "What is the agent explicitly blocked waiting on the HUMAN USER to reply with?",
        {
            "question": "asking the human user for specific missing information or clarification before continuing",
            "decision": "asking the human user to approve, choose an option, or say yes/no before continuing",
            "manual_action": "paused mid-task and cannot continue until the human runs a prerequisite command, logs in, or changes a setting and replies to confirm (NOT post-completion how-to or usage instructions)",
            "none": "not blocked on the human user; finished work, usage instructions, informational status update, optional follow-up offer, or waiting on another agent/peer/job",
        },
    ),
}

_CHROME_LINE = re.compile(
    r"^\s*(?:"
    r"[─━═]{4,}|"
    r"[❯›>]\s*$|"
    r"⏵⏵\s*bypass permissions|"
    r"✔\s*Update installed|"
    r"Context left|"
    r"\?\s*for shortcuts|"
    r"(?:auto|plan|accept-edits)\s+·\s+.*(?:quota\s+\d+%|▓|░)"
    r")",
    re.I,
)
_TURN_FOOTER = re.compile(r"^\s*[✻✳✢✶·*]\s*(?:Cooked|Worked|Churned|Baked|Brewed|Thought|Sautéed)\s+for\b", re.I)
_AGY_TOOL_OR_THOUGHT = re.compile(
    r"^\s*(?:○\s+Thought\s+for\b|●\s+(?:Called|Ran|Explored|Read|Edited|Wrote|Created|Deleted|Checked|Searched|Updated|Listed|Fetched)\b|…\s+\d+\s+more\s+actions?\b)",
    re.I,
)


def register_feature() -> None:
    try:
        registry.register_feature(FEATURE_ID, CAP_DECIDE, LABEL_KEY, DESCRIPTION_KEY, group=FEATURE_GROUP)
    except ByoaiError:
        pass


@dataclass(frozen=True)
class ResponseQuestion:

    id: str
    session_id: str
    fingerprint: str
    kind: str
    question: str
    body: str
    created_at: str
    family: Optional[str] = None
    confidence: Optional[float] = None


@dataclass(frozen=True)
class Classification:

    waiting: bool
    kind: str
    confidence: Optional[float] = None


def response_item_id(session_id: str, fingerprint: str) -> str:
    return f"rq:{session_id}:{fingerprint[:16]}"


def response_fingerprint(session_id: str, text: str) -> str:
    norm = "\n".join(ln.rstrip() for ln in (text or "").strip().splitlines())
    return hashlib.sha256(f"{session_id}|{norm}".encode("utf-8")).hexdigest()


def extract_ask_excerpt(text: str, limit: int = QUESTION_EXCERPT_MAX_CHARS) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    if not paragraphs:
        return fit_text(cleaned[-limit:], limit)
    picked: List[str] = []
    total = 0
    for para in reversed(paragraphs):
        cost = len(para) + (2 if picked else 0)
        if picked and total + cost > limit:
            break
        picked.append(para)
        total += cost
    picked.reverse()
    joined = "\n\n".join(picked)
    return fit_text(joined, limit)


def _read_tail_lines(path: Path, max_bytes: int = TRANSCRIPT_TAIL_BYTES) -> List[str]:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
                handle.readline()
            raw = handle.read()
    except OSError:
        return []
    return raw.decode("utf-8", errors="ignore").splitlines()


def _last_claude_assistant_text(path: Path) -> Optional[str]:
    chunks: List[str] = []
    for line in reversed(_read_tail_lines(path)):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        rtype = rec.get("type")
        if rtype == "user":
            if chunks:
                break
            msg = rec.get("message") or {}
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                break
            if isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "text" and str(b.get("text") or "").strip()
                for b in content
            ):
                break
            continue
        if rtype != "assistant":
            continue
        msg = rec.get("message") or {}
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            chunks.append(content.strip())
        elif isinstance(content, list):
            parts = [
                str(b.get("text") or "").strip()
                for b in content
                if isinstance(b, dict) and b.get("type") == "text" and str(b.get("text") or "").strip()
            ]
            if parts:
                chunks.append("\n\n".join(parts))
    if not chunks:
        return None
    chunks.reverse()
    return "\n\n".join(chunks).strip() or None


def _last_codex_assistant_text(path: Path) -> Optional[str]:
    for line in reversed(_read_tail_lines(path)):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        rtype = rec.get("type")
        payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
        if rtype == "event_msg" and payload.get("type") == "agent_message":
            msg = str(payload.get("message") or "").strip()
            if msg:
                return msg
        if rtype == "response_item" and payload.get("role") == "assistant":
            content = payload.get("content")
            if isinstance(content, list):
                parts = [
                    str(b.get("text") or "").strip()
                    for b in content
                    if isinstance(b, dict) and b.get("type") in ("output_text", "text") and str(b.get("text") or "").strip()
                ]
                if parts:
                    return "\n\n".join(parts)
            elif isinstance(content, str) and content.strip():
                return content.strip()
        if rtype == "event_msg" and payload.get("type") == "user_message":
            break
    return None


def _last_pane_response_text(pane_text: str) -> Optional[str]:
    lines = (pane_text or "").splitlines()
    end = len(lines)
    for i in range(len(lines) - 1, -1, -1):
        if _TURN_FOOTER.match(lines[i]):
            end = i
            break
    while end > 0 and (not lines[end - 1].strip() or _CHROME_LINE.match(lines[end - 1])):
        end -= 1
    if end <= 0:
        return None
    start = max(0, end - 45)
    for i in range(end - 1, start - 1, -1):
        stripped = lines[i].lstrip()
        if _AGY_TOOL_OR_THOUGHT.match(lines[i]) or "(ctrl+o to expand)" in lines[i]:
            start = i + 1
            break
        if stripped.startswith(("⏺ ", "● ")):
            start = i
            break
    kept = [ln.rstrip() for ln in lines[start:end] if not _CHROME_LINE.match(ln)]
    text = "\n".join(kept).strip()
    if text.startswith(("⏺ ", "● ")):
        text = text[2:].strip()
    return text or None


def read_last_response_sync(info: Any, watcher: Optional[Any], manager: Any) -> Optional[str]:
    family = getattr(info, "agent_family", None)
    text: Optional[str] = None
    if family == FAMILY_CLAUDE:
        path = locate_ask_path(info, watcher)
        if path is not None:
            text = _last_claude_assistant_text(path)
    elif family == FAMILY_CODEX:
        reader = getattr(watcher, "_reader", None) if watcher is not None else None
        rollout_for = getattr(reader, "rollout_for", None)
        rollout = rollout_for(info.session.id) if callable(rollout_for) else None
        if rollout is not None:
            text = _last_codex_assistant_text(Path(rollout))
    if not text and getattr(info, "tmux_session", None):
        from src.core.attention_reader import AttentionEvidenceReader  # noqa: PLC0415

        socket = manager.tmux_socket_name() if hasattr(manager, "tmux_socket_name") else None
        captured = AttentionEvidenceReader._capture(socket, str(info.tmux_session), 80)
        if captured:
            text = _last_pane_response_text(captured)
    if not text:
        return None
    redacted = redact(text).strip()
    return redacted if len(redacted) >= MIN_RESPONSE_CHARS else None


def _true_probability(answer: Any) -> Optional[float]:
    if not isinstance(answer, dict):
        return None
    direct = answer.get("probability")
    if isinstance(direct, (int, float)) and not isinstance(direct, bool):
        return float(direct)
    probs = answer.get("probabilities")
    if isinstance(probs, dict):
        for key in (True, "true", "True", "yes"):
            val = probs.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
    return None


async def classify_response(
    text: str,
    *,
    decide_fn: Optional[Callable[..., Any]] = None,
    timeout: float = DECIDE_TIMEOUT_SECONDS,
) -> Optional[Classification]:
    trimmed = (text or "").strip()
    if len(trimmed) < MIN_RESPONSE_CHARS:
        return Classification(waiting=False, kind="none", confidence=0.0)
    tail = trimmed[-CLASSIFY_INPUT_MAX_CHARS:]
    call = decide_fn or gateway.decide
    try:
        result = await asyncio.wait_for(
            call(FEATURE_ID, state=tail, questions=DECIDE_QUESTIONS),
            timeout=timeout,
        )
    except (NotConfigured, ByoaiError, asyncio.TimeoutError, OSError) as exc:
        logger.debug("response_question_classify_skipped", error_type=type(exc).__name__)
        return None
    answers = getattr(result, "answers", None) or {}
    wait_ans = answers.get("waiting_on_human") or {}
    kind_ans = answers.get("kind") or {}
    waiting = bool(wait_ans.get("value") is True)
    kind = str(kind_ans.get("value") or "none")
    prob = _true_probability(wait_ans)
    if not waiting or kind not in VALID_KINDS:
        return Classification(waiting=False, kind="none", confidence=prob)
    threshold = MIN_MANUAL_ACTION_CONFIDENCE if kind == "manual_action" else MIN_CONFIDENCE
    if prob is not None and prob < threshold:
        return Classification(waiting=False, kind="none", confidence=prob)
    return Classification(waiting=True, kind=kind, confidence=prob)


class ResponseQuestionStore:

    def __init__(self, *, classify_fn: Optional[Callable[..., Any]] = None) -> None:
        self._active: "OrderedDict[str, ResponseQuestion]" = OrderedDict()
        self._checked: "OrderedDict[str, str]" = OrderedDict()
        self._dismissed: "OrderedDict[str, str]" = OrderedDict()
        self._tasks: Dict[str, "asyncio.Task[None]"] = {}
        self._listeners: List[Callable[[str], None]] = []
        self._classify_fn = classify_fn or classify_response

    def subscribe(self, listener: Callable[[str], None]) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def _notify(self, session_id: str) -> None:
        for listener in list(self._listeners):
            try:
                listener(session_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("response_question_listener_failed", session_id=session_id, error_type=type(exc).__name__)

    def is_waiting(self, session_id: str) -> bool:
        return session_id in self._active

    def get(self, session_id: str) -> Optional[ResponseQuestion]:
        return self._active.get(session_id)

    def get_by_id(self, item_id: str) -> Optional[ResponseQuestion]:
        return next((item for item in self._active.values() if item.id == item_id), None)

    def all(self) -> List[ResponseQuestion]:
        return list(self._active.values())

    def _remember(self, bucket: "OrderedDict[str, str]", session_id: str, fp: str) -> None:
        bucket[session_id] = fp
        bucket.move_to_end(session_id)
        while len(bucket) > MAX_HISTORY:
            bucket.popitem(last=False)

    def set(self, item: ResponseQuestion) -> bool:
        if self._dismissed.get(item.session_id) == item.fingerprint:
            return False
        existing = self._active.get(item.session_id)
        if existing is not None and existing.fingerprint == item.fingerprint:
            return False
        self._active[item.session_id] = item
        self._active.move_to_end(item.session_id)
        while len(self._active) > MAX_ACTIVE:
            self._active.popitem(last=False)
        self._notify(item.session_id)
        return True

    def clear(self, session_id: str, *, dismiss: bool = False, fingerprint: Optional[str] = None) -> bool:
        existing = self._active.get(session_id)
        if existing is None:
            if dismiss and fingerprint:
                self._remember(self._dismissed, session_id, fingerprint)
            return False
        if fingerprint is not None and existing.fingerprint != fingerprint:
            return False
        del self._active[session_id]
        if dismiss:
            self._remember(self._dismissed, session_id, existing.fingerprint)
        self._notify(session_id)
        return True

    def on_busy(self, session_id: str) -> None:
        task = self._tasks.pop(session_id, None)
        if task is not None and not task.done():
            task.cancel()
        if session_id in self._active:
            self.clear(session_id, dismiss=False)

    def on_done_edge(self, manager: Any, watcher: Optional[Any], target: Any, observation: Optional[Any]) -> None:
        session_id = str(getattr(target, "session_id", "") or "")
        if not session_id or session_id.startswith("remote:"):
            return
        if observation is not None:
            ev = getattr(observation, "evidence", None)
            if getattr(ev, "dialog", None) is not None or shown_screen(observation) is not None:
                return
            if getattr(ev, "shell_only", None) is True or getattr(ev, "no_agent", None) is True:
                return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        prev = self._tasks.pop(session_id, None)
        if prev is not None and not prev.done():
            prev.cancel()
        task = loop.create_task(self._evaluate(manager, watcher, session_id))
        self._tasks[session_id] = task
        task.add_done_callback(lambda t, sid=session_id: self._tasks.pop(sid, None) if self._tasks.get(sid) is t else None)

    async def _evaluate(self, manager: Any, watcher: Optional[Any], session_id: str) -> None:
        try:
            info = await manager.get_session_info(session_id)
            if info is None or str(info.session.id).startswith("remote:"):
                return
            if getattr(info, "agent_family", None) == "shell":
                return
            text = await asyncio.to_thread(read_last_response_sync, info, watcher, manager)
            if not text:
                return
            fp = response_fingerprint(session_id, text)
            if self._checked.get(session_id) == fp or self._dismissed.get(session_id) == fp:
                return
            self._remember(self._checked, session_id, fp)
            verdict = await self._classify_fn(text)
            if verdict is None or not verdict.waiting:
                return
            if watcher is not None:
                obs = watcher.observation_for(session_id)
                if obs is not None:
                    if obs.verdict.state == STATE_BUSY or getattr(obs.evidence, "dialog", None) is not None:
                        return
                    if obs.verdict.state != STATE_DONE_IDLE:
                        return
            item = ResponseQuestion(
                id=response_item_id(session_id, fp),
                session_id=session_id,
                fingerprint=fp,
                kind=verdict.kind,
                question=extract_ask_excerpt(text),
                body=fit_text(text, BODY_MAX_CHARS),
                created_at=datetime.now(timezone.utc).isoformat(),
                family=getattr(info, "agent_family", None),
                confidence=verdict.confidence,
            )
            if self.set(item):
                logger.info("response_question_detected", session_id=session_id, kind=item.kind,
                            confidence=item.confidence, fp=fp[:12])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("response_question_evaluate_failed", session_id=session_id, error_type=type(exc).__name__)


class ResponseQuestionProvider:

    def __init__(self, store: ResponseQuestionStore, get_manager: Callable[[], Any]) -> None:
        self._store = store
        self._manager = get_manager

    def signature(self) -> frozenset:
        return frozenset((SOURCE_RESPONSE_QUESTION, item.id, item.fingerprint) for item in self._store.all())

    async def items(self) -> List[Dict[str, Any]]:
        manager = self._manager()
        if manager is None:
            return []
        out: List[Dict[str, Any]] = []
        for item in self._store.all():
            info = await manager.get_session_info(item.session_id)
            if info is None or str(info.session.id).startswith("remote:"):
                continue
            out.append({
                "id": item.id,
                "source": SOURCE_RESPONSE_QUESTION,
                "host": "local",
                "session_id": info.session.id,
                "session_name": getattr(info, "label", None) or getattr(info.session, "name", None) or info.tmux_session,
                "tmux_session": info.tmux_session,
                "project": info.project_name,
                "family": item.family or getattr(info, "agent_family", None),
                "kind": item.kind,
                "question": item.question,
                "body": item.body,
                "options": [],
                "rows": [],
                "has_other": True,
                "fingerprint": item.fingerprint,
                "created_at": item.created_at,
            })
        return out


_STORE: Optional[ResponseQuestionStore] = None


def get_store() -> ResponseQuestionStore:
    global _STORE
    if _STORE is None:
        _STORE = ResponseQuestionStore()
    return _STORE


def reset_store_for_tests(store: Optional[ResponseQuestionStore] = None) -> ResponseQuestionStore:
    global _STORE
    _STORE = store if store is not None else ResponseQuestionStore()
    return _STORE
