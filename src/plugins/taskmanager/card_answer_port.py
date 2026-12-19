
from __future__ import annotations

import asyncio
from typing import Any, Dict, List

from src.plugins.sdk import CplugContext
from src.plugins.sdk import task_manager_seams as seams
from src.plugins.taskmanager import plugin_answers, question_toasts, send_queue, service
from src.plugins.taskmanager.answer_writer import AnswerWriter
from src.plugins.taskmanager.rules import TaskManagerAnswered, TaskManagerError, TaskManagerInvalid, TaskManagerNotFound


def _reason(exc: TaskManagerError) -> str:
    if isinstance(exc, plugin_answers.TaskManagerNotClaimed):
        return seams.NOT_CLAIMED
    if isinstance(exc, TaskManagerAnswered):
        return seams.ALREADY_ANSWERED
    if isinstance(exc, TaskManagerNotFound):
        return seams.NOT_FOUND
    if isinstance(exc, TaskManagerInvalid):
        return seams.INVALID
    raise exc


class CardAnswerPort:

    def __init__(self, ctx: CplugContext) -> None:
        self._ctx = ctx

    async def open_questions(self, claims: seams.Claims) -> List[Dict[str, Any]]:
        store = service.store(self._ctx)
        return await asyncio.to_thread(lambda: AnswerWriter(store).open_command_questions(claims))

    async def answer(self, item_id: int, question_id: int, option: str, plugin_id: str, claims: seams.Claims) -> Dict[str, Any]:
        store = service.store(self._ctx)
        try:
            done = await asyncio.to_thread(lambda: AnswerWriter(store).answer_by_plugin(item_id, question_id, option, plugin_id, claims))
        except TaskManagerError as exc:
            raise seams.CardAnswerRefused(_reason(exc), str(exc)[:200]) from exc
        await asyncio.to_thread(lambda: question_toasts.dismiss(self._ctx, item_id))
        await send_queue.queue_owner_write(self._ctx, done["item"])
        return {"message_id": int(done["message"]["id"])}


def register(ctx: CplugContext) -> None:
    seams.register_card_answerer(CardAnswerPort(ctx))


def unregister() -> None:
    seams.unregister_card_answerer()


__all__ = ["CardAnswerPort", "register", "unregister"]
