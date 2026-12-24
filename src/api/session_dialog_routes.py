
from __future__ import annotations

from typing import Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request

from src.api.peer_auth import require_peer_sessions
from src.api.remote_route_guard import refuse_remote
from src.core.approvals import response_questions
from src.core.approvals.answer import AnswerRefused, Choice
from src.core.approvals.answer_all import QuestionAnswer
from src.core.approvals.ask_questions import served_fields
from src.core.approvals.deliver import (
    SOURCE_OWNER, SOURCE_OWNER_BANNER, SOURCE_OWNER_PHONE, deliver_answer, deliver_answers)
from src.core.mcp import key_gate
from src.core.sessions import guarded_paste
from src.models.dialogs import (
    DialogAnswerRequest, DialogAnswerResponse, DialogResponse, QuestionsAnswerRequest, QuestionsAnswerResponse,
    ResponseQuestionActionResponse, ResponseQuestionDismissRequest, ResponseQuestionReplyRequest)

logger = structlog.get_logger()
router = APIRouter()


def _source(claimed: Optional[str]) -> str:
    return {"owner_banner": SOURCE_OWNER_BANNER, "owner_phone": SOURCE_OWNER_PHONE}.get(claimed or "", SOURCE_OWNER)


def _refuse(session_id: str, reason: str) -> HTTPException:
    logger.info("session_dialog_refused", session_id=session_id, reason=reason)
    return HTTPException(status_code=409, detail={"reason": reason})


async def _info(request: Request, session_id: str):
    manager = request.app.state.session_manager
    refuse_remote(manager, session_id, "answering a dialog")
    info = await manager.get_session_info(session_id)
    if info is None:
        raise HTTPException(status_code=404, detail=f"No session with id {session_id!r}")
    return manager, info


@router.get("/sessions/{session_id}/dialog", response_model=DialogResponse,
            dependencies=[Depends(require_peer_sessions)])
async def get_dialog(request: Request, session_id: str, fresh: bool = False) -> DialogResponse:
    """The open dialog from the latest watcher observation, or ``{"dialog": null}``.

    Inputs: session_id (str) - either id shape; fresh (bool) - capture the pane now and answer ``pane`` (open, clear or
      unreadable) with the dialog on it: a paired computer asks this before an agent's keys go out (``mcp/key_gate.py``).
    Output: DialogResponse. Without ``fresh`` no pane is captured. A live
      AskUserQuestion also carries ``questions`` (every question with option descriptions, read from the
      conversation transcript), ``questions_fingerprint`` and ``questions_state`` (``approvals.md``).
    Example: GET /api/v1/sessions/ses_abc/dialog
    """
    _, info = await _info(request, session_id)
    if fresh:
        pane, shown = await key_gate.read_pane(request.app, info)
        return DialogResponse(dialog=shown, pane=pane)
    watcher = getattr(request.app.state, "attention_watcher", None)
    observation = watcher.observation_for(info.session.id) if watcher is not None else None
    dialog = observation.evidence.dialog if observation is not None else None
    if dialog is None:
        return DialogResponse(dialog=None)
    return DialogResponse(dialog={**dialog.to_dict(), **await served_fields(info, watcher, dialog)})


@router.post("/sessions/{session_id}/dialog/answer", response_model=DialogAnswerResponse,
             dependencies=[Depends(require_peer_sessions)])
async def answer_session_dialog(request: Request, session_id: str,
                                body: DialogAnswerRequest) -> DialogAnswerResponse:
    """Answer the session's open dialog if it is still the one the caller saw.

    Inputs: session_id (str); body (DialogAnswerRequest) - fingerprint plus one choice.
    Output: DialogAnswerResponse. Raises: 404 unknown session; 409 ``{reason}``
      (session_gone, not_running, or any AnswerRefused reason); 422 bad body.
    Example: POST .../dialog/answer {"fingerprint": "<64 hex>", "choice": {"option": "Blue"}, "source": "owner_banner"}
    """
    manager, info = await _info(request, session_id)
    choice = Choice(option=body.choice.option, options=body.choice.options, other=body.choice.other,
                    dismiss=bool(body.choice.dismiss), plain=body.choice.plain)
    try:
        dialog = await deliver_answer(manager=manager, watcher=getattr(request.app.state, "attention_watcher", None),
                                      info=info, fingerprint=body.fingerprint, choice=choice, source=_source(body.source))
    except AnswerRefused as exc:
        raise _refuse(session_id, exc.reason) from exc
    return DialogAnswerResponse(kind=dialog.kind, fingerprint=dialog.fingerprint)


@router.post("/sessions/{session_id}/dialog/answer-all", response_model=QuestionsAnswerResponse,
             dependencies=[Depends(require_peer_sessions)])
async def answer_session_questions(request: Request, session_id: str,
                                   body: QuestionsAnswerRequest) -> QuestionsAnswerResponse:
    """Answer EVERY question of the session's open AskUserQuestion and submit once (issue #1548).

    Inputs: session_id (str); body (QuestionsAnswerRequest) - the ``questions_fingerprint`` served on the dialog
      and one answer per question, in order. Output: QuestionsAnswerResponse. Raises: 404 unknown session;
      409 ``{reason}`` (any AnswerRefused reason; the driver stops at the first drift and presses nothing more);
      422 bad body. A startup screen is never answered here: only the owner's own click answers it.
    Example: POST .../dialog/answer-all {"questions_fingerprint": "<64 hex>", "answers": [{"option": "Blue"}, {"options": ["Cheese"]}]}
    """
    manager, info = await _info(request, session_id)
    answers = [QuestionAnswer(option=a.option, options=None if a.options is None else tuple(a.options),
                              other=a.other, notes=a.notes) for a in body.answers]
    try:
        via = await deliver_answers(manager=manager, watcher=getattr(request.app.state, "attention_watcher", None),
                                    info=info, questions_fingerprint=body.questions_fingerprint, answers=answers,
                                    source=_source(body.source))
    except AnswerRefused as exc:
        raise _refuse(session_id, exc.reason) from exc
    return QuestionsAnswerResponse(count=len(answers), via=via, questions_fingerprint=body.questions_fingerprint)


@router.post("/sessions/{session_id}/response-question/reply", response_model=ResponseQuestionActionResponse,
             dependencies=[Depends(require_peer_sessions)])
async def reply_response_question(request: Request, session_id: str,
                                  body: ResponseQuestionReplyRequest) -> ResponseQuestionActionResponse:
    """Deliver the owner's reply to a JEV-detected conversational question and clear the card (#3562)."""
    _, info = await _info(request, session_id)
    row_id = info.session.id
    store = response_questions.get_store()
    rq = store.get(row_id)
    if rq is None or rq.fingerprint != body.fingerprint:
        raise _refuse(session_id, "stale")
    store.clear(row_id, dismiss=False, fingerprint=body.fingerprint)
    try:
        await guarded_paste.paste_through_gates(
            request.app.state,
            row_id,
            body.text,
            guarded_paste.GateOptions(fresh_dialog_check=True, owner_words=True),
        )
    except guarded_paste.PasteRefused as exc:
        if exc.code != guarded_paste.DELIVERY_UNCERTAIN:
            store.set(rq)
        raise _refuse(session_id, exc.code) from exc
    store.clear(row_id, dismiss=True, fingerprint=body.fingerprint)
    logger.info("response_question_replied", session_id=row_id, fingerprint=body.fingerprint[:12])
    return ResponseQuestionActionResponse(ok=True, fingerprint=body.fingerprint)


@router.post("/sessions/{session_id}/response-question/dismiss", response_model=ResponseQuestionActionResponse,
             dependencies=[Depends(require_peer_sessions)])
async def dismiss_response_question(request: Request, session_id: str,
                                    body: ResponseQuestionDismissRequest) -> ResponseQuestionActionResponse:
    """Dismiss a JEV-detected conversational question without sending anything to the pane (#3562)."""
    _, info = await _info(request, session_id)
    row_id = info.session.id
    store = response_questions.get_store()
    rq = store.get(row_id)
    if rq is None or rq.fingerprint != body.fingerprint:
        raise _refuse(session_id, "stale")
    store.clear(row_id, dismiss=True, fingerprint=body.fingerprint)
    logger.info("response_question_dismissed", session_id=row_id, fingerprint=body.fingerprint[:12])
    return ResponseQuestionActionResponse(ok=True, fingerprint=body.fingerprint)
