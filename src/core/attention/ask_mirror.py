
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional

import structlog

from src.core.attention.evidence import REASON_PERMISSION, REASON_PLAN_APPROVAL, REASON_QUESTION
from src.core.swarm import switch
from src.plugins.sdk import ask_events

logger = structlog.get_logger()

MIRRORED = (REASON_QUESTION, REASON_PERMISSION, REASON_PLAN_APPROVAL)
MAX_TEXT = 600


def card_text(toast: Any) -> str:
    detail = getattr(toast, "detail", None)
    parts = [getattr(toast, "title", "") or "", getattr(detail, "snippet", None) or getattr(toast, "body", None) or ""]
    return ": ".join(" ".join(p.split()) for p in parts if p and p.strip())[:MAX_TEXT] or "an agent is waiting for you in the terminal"


def opened(session_id: str, key: str, reason: Optional[str], toast: Any) -> None:
    if reason in MIRRORED and switch.is_on():
        ask_events.publish(ask_events.AskEvent(session_id, key, True, reason or "", card_text(toast)))


def closed(session_id: str, key: str) -> None:
    ask_events.publish(ask_events.AskEvent(session_id, key, False))


def _pick(options: tuple, text: str) -> Optional[str]:
    said = " ".join(text.split()).casefold()
    if said.isdigit():
        index = int(said) - 1
        return options[index] if 0 <= index < len(options) else None
    return next((o for o in options if " ".join(o.split()).casefold() == said), None)


def answerer(app_state: Any) -> Callable[[str, str], Awaitable[bool]]:

    async def answer(session_id: str, text: str) -> bool:
        from src.core.approvals.answer import AnswerRefused, Choice
        from src.core.approvals.deliver import SOURCE_OWNER, deliver_answer
        from src.core.approvals.extract import KIND_ASK

        manager, watcher = app_state.session_manager, getattr(app_state, "attention_watcher", None)
        if session_id.startswith("remote:") or watcher is None:
            return False
        info = await manager.get_session_info(session_id)
        observation = watcher.observation_for(session_id) if info is not None else None
        dialog = observation.evidence.dialog if observation is not None else None
        if dialog is None or dialog.kind != KIND_ASK or dialog.startup_kind or dialog.multi_select or dialog.tabs:
            return False
        label = _pick(dialog.options, text)
        if label is None:
            return False
        try:
            await deliver_answer(manager=manager, watcher=watcher, info=info, fingerprint=dialog.fingerprint,
                                 choice=Choice(option=label), source=SOURCE_OWNER)
        except AnswerRefused as exc:
            logger.info("ask_mirror_answer_refused", session_id=session_id, reason=exc.reason)
            return False
        return True

    return answer
