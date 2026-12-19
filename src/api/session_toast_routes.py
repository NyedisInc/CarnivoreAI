
import json

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from src.api import peer_ws_auth
from src.api.auth import require_auth
from src.api.one_shot_routes import paste_refusal_to_http
from src.api.peer_auth import require_peer_sessions
from src.api.websocket import connection_manager
from src.core import session_change_notice, toast_auto_ack
from src.core.sessions import guarded_paste
from src.models import (
    CreateToastRequest,
    SuccessResponse,
    Toast,
    ToastAckMessage,
    ToastNewMessage,
)
from src.api.error_response import api_error
from typing import List

logger = structlog.get_logger()
router = APIRouter()


def _owner_key(request: Request, session_id: str) -> str:
    if getattr(request.state, "peer_grant", None) is None:
        return session_id
    return peer_ws_auth.local_session_id(request.app.state.services.registry, session_id)




@router.get(
    "/sessions/{session_id}/toasts",
    response_model=List[Toast],
    dependencies=[Depends(require_peer_sessions)],
)
async def list_session_toasts(
    request: Request, session_id: str, unacked: bool = False
):
    """List toasts for a session, optionally filtered to unacked-only.

    Used by the client on (re)attach to backfill any toast that fired
    while the browser was disconnected. Newest-first. Returns an empty
    list (NOT 404) when the session has no toasts - the launchpad polls
    speculatively and an empty array is the right success shape.
    """
    return request.app.state.services.toasts.get(_owner_key(request, session_id), unacked)


@router.post(
    "/sessions/{session_id}/toasts",
    response_model=Toast,
    status_code=201,
    dependencies=[Depends(require_peer_sessions)],
)
async def create_session_toast(
    request: Request, session_id: str, body: CreateToastRequest
):
    """Record a toast on a session and broadcast it to the browsers bound to it.

    A paired Mac may call this too (``peer_forward`` lists it); it names the session by tmux name and the
    name is mapped through ``_owner_key`` to one of this Mac's own sessions, like the list and ack routes.

    NOT GATED BY THE PER-SESSION NOTIFICATION MUTE, and that is a decision
    rather than an oversight. The mute suppresses the alerts an AGENT
    raises about itself; this route is the app's own channel, and the
    plan it comes from preserves action errors explicitly. Muting a
    session must not stop the app telling its user that something the
    user just did failed. The EXTERNAL push is still covered: the event
    ``record_toast`` emits is stamped with the session's policy, so the
    dispatcher drops it for a muted session either way.

    Returns 404 when the session id is unknown.
    """
    session_manager = request.app.state.session_manager
    session_id = _owner_key(request, session_id)
    try:
        toast = session_manager.record_toast(
            session_id=session_id,
            kind=body.kind,
            title=body.title,
            body=body.body,
            notify_type="agent.message",
        )
    except ValueError as e:
        raise api_error(404, "not_found", e, step="create_session_toast") from e
    if body.detail is not None:
        toast = request.app.state.services.toasts.describe(
            toast.session_id, toast.id, body.detail
        ) or toast

    try:
        payload = ToastNewMessage(toast=toast).model_dump_json()
        await connection_manager.broadcast_to_session(session_id, payload)
        session_change_notice.publish(request.app.state, json.loads(payload))
    except Exception as exc:
        logger.warning("toast_broadcast_failed", session_id=session_id, error=str(exc))

    return toast


@router.post(
    "/toasts/{toast_id}/ack",
    response_model=SuccessResponse,
    dependencies=[Depends(require_peer_sessions)],
)
async def ack_toast(request: Request, toast_id: str, session_id: str):
    """Mark a toast acknowledged and broadcast the ack to the session.

    ``session_id`` is a required query parameter (not body) so this is a
    cleanly bookmarkable / curlable URL. The broadcast lets OTHER browsers
    attached to the same session dismiss the toast in lockstep - no
    localStorage cross-tab sync needed.

    Idempotent at the storage layer: a double-click won't re-broadcast.

    ALWAYS 200, and the message is what carries the outcome. This
    docstring used to claim a 404 for a toast id unknown to this session;
    it never did that - the branch below returns ``success=true`` with
    "No-op" for BOTH "not in this session's bucket" and "already acked",
    because the storage layer treats them as the same non-change.
    Corrected 2026-09-08 while writing tests/test_toast_cross_session.py,
    which asserts the resulting STATE rather than the status code.

    THE SCOPING IS STILL REAL, and it is what keeps a dismissal per
    session now that raising is global (see src/api/toast_routes.py):
    ``ack_toast`` walks ONLY ``session_id``'s bucket, so acking session
    B's toast id under session A leaves B's record untouched. The
    isolation lives in the storage walk, not in the status code.
    """
    session_manager = request.app.state.session_manager
    session_id = _owner_key(request, session_id)
    changed = request.app.state.services.toasts.ack(
        session_id, toast_id, toast_auto_ack.ACK_REASON_DISMISSED
    )
    if not changed:
        return SuccessResponse(success=True, message="No-op")

    try:
        await connection_manager.broadcast_to_session(
            session_id,
            ToastAckMessage(toast_id=toast_id).model_dump_json(),
        )
    except Exception as exc:
        logger.warning(
            "toast_ack_broadcast_failed",
            session_id=session_id,
            toast_id=toast_id,
            error=str(exc),
        )

    return SuccessResponse(success=True, message="Toast acknowledged")


class ToastReplyRequest(BaseModel):
    """Owner inline reply to a review/notification toast, delivered through guarded paste."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=1, max_length=256)
    text: str = Field(..., min_length=1, max_length=4000)
    ack: bool = True


@router.post(
    "/toasts/{toast_id}/reply",
    response_model=SuccessResponse,
    dependencies=[Depends(require_auth)],
)
async def reply_toast(request: Request, toast_id: str, body: ToastReplyRequest) -> SuccessResponse:
    """Deliver an owner reply straight to the toast's session through guarded paste and mark it answered.

    Inputs: toast_id (str); body (ToastReplyRequest: session_id, text, ack=True).
    Output: SuccessResponse.
    Raises: HTTPException 422 (blank text); HTTPException 404/409/500 (guarded paste refusal).
    """
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail={"code": "empty_reply", "message": "Reply text cannot be empty"})

    session_id = _owner_key(request, body.session_id)
    try:
        await guarded_paste.paste_through_gates(
            request.app.state,
            session_id,
            text,
            guarded_paste.GateOptions(fresh_dialog_check=True, owner_words=True),
        )
    except guarded_paste.PasteRefused as exc:
        raise paste_refusal_to_http(exc) from exc

    if body.ack:
        changed = request.app.state.services.toasts.ack(
            session_id, toast_id, toast_auto_ack.ACK_REASON_ANSWERED
        )
        if changed:
            try:
                await connection_manager.broadcast_to_session(
                    session_id,
                    ToastAckMessage(toast_id=toast_id).model_dump_json(),
                )
            except Exception as exc:
                logger.warning(
                    "toast_reply_ack_broadcast_failed",
                    session_id=session_id,
                    toast_id=toast_id,
                    error=str(exc),
                )

    logger.info("toast_reply_delivered", session_id=session_id, toast_id=toast_id, ack=body.ack)
    return SuccessResponse(success=True, message="Reply delivered")
