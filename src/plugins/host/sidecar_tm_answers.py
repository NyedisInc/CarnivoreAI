
from __future__ import annotations

from typing import Any, Callable, Dict, Optional, Tuple

import structlog

from src.plugins.runtime import guards
from src.plugins.runtime.dispatch import PluginContext
from src.plugins.sdk import task_manager_seams as seams

logger = structlog.get_logger()

NOT_CLAIMED = seams.NOT_CLAIMED
ALREADY_ANSWERED = seams.ALREADY_ANSWERED
_CODES = {seams.NOT_CLAIMED: NOT_CLAIMED, seams.ALREADY_ANSWERED: ALREADY_ANSWERED, seams.NOT_FOUND: "not_found", seams.INVALID: "invalid_params"}
QUESTIONS, ANSWER = "questions", "answer"
OPTION_MAX = 64
_ID_MAX = 2 ** 53


def _whole(params: Dict[str, Any], name: str) -> int:
    value = params.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < _ID_MAX:
        raise guards.Refused("invalid_params", f"{name} must be a positive whole number")
    return value


def _option(params: Dict[str, Any]) -> str:
    value = params.get("option")
    if not isinstance(value, str) or not value or len(value) > OPTION_MAX:
        raise guards.Refused("invalid_params", f"option must be an option id of at most {OPTION_MAX} characters")
    return value


def _refusal(exc: seams.CardAnswerRefused) -> guards.Refused:
    code = _CODES.get(exc.reason, "unavailable")
    return guards.Refused(code, str(exc)[:200], {"reason": code})


class SidecarQuestionAnswers:

    def __init__(self, patterns_of: Callable[[str], Optional[Tuple[str, ...]]],
                 answerer_of: Callable[[], Optional[seams.CardAnswerer]] = seams.card_answerer) -> None:
        self._patterns_of, self._answerer_of = patterns_of, answerer_of

    def _claims(self, plugin_id: str) -> seams.Claims:
        patterns = self._patterns_of(plugin_id)
        if not patterns:
            raise guards.Refused(NOT_CLAIMED, "this plugin has no live command actions with contains patterns", {"reason": NOT_CLAIMED})
        return seams.contains_matcher(patterns)

    def _answerer(self) -> seams.CardAnswerer:
        answerer = self._answerer_of()
        if answerer is None:
            raise guards.Refused("unavailable", "the Task Manager is off", {"reason": "task_manager_off"})
        return answerer

    async def questions(self, plugin_id: str) -> Dict[str, Any]:
        claims = self._claims(plugin_id)
        return {"questions": await self._answerer().open_questions(claims)}

    async def answer(self, plugin_id: str, item_id: int, question_id: int, option: str) -> Dict[str, Any]:
        claims = self._claims(plugin_id)
        try:
            done = await self._answerer().answer(item_id, question_id, option, plugin_id, claims)
        except seams.CardAnswerRefused as exc:
            logger.info("cplug_card_answer_refused", cplug=plugin_id, item=item_id, question=question_id, reason=exc.reason)
            raise _refusal(exc) from exc
        logger.info("cplug_card_answered", cplug=plugin_id, item=item_id, question=question_id, option=option)
        return {"answered": True, "item_id": item_id, "question_id": question_id, "option": option, "message_id": done["message_id"]}

    async def call(self, ctx: PluginContext, verb: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if verb == QUESTIONS:
            return await self.questions(ctx.plugin_id)
        return await self.answer(ctx.plugin_id, _whole(params, "item_id"), _whole(params, "question_id"), _option(params))


__all__ = ["ALREADY_ANSWERED", "ANSWER", "NOT_CLAIMED", "QUESTIONS", "SidecarQuestionAnswers"]
