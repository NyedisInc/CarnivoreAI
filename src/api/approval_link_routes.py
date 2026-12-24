
from __future__ import annotations

from typing import List, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from src.api import agent_action_routes, session_dialog_routes
from src.api.auth import require_auth, security
from src.api.error_response import api_error
from src.core.api_keys import store as api_key_store
from src.core.mcp.approvals import typed_confirm
from src.core.mcp.events import owner_link
from src.core.mcp.events.owner_link import LinkError, LinkRecord
from src.models.dialogs import AnswerChoice, DialogAnswerRequest

logger = structlog.get_logger()
class UnknownChoiceError(ValueError):
    pass


class InvalidPickError(ValueError):
    pass


async def refuse_api_key(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> None:
    if credentials is not None and api_key_store.is_api_key(credentials.credentials):
        raise api_error(403, "approval_link_needs_owner_login", None, why="api_key")


router = APIRouter(prefix="/approval-links", tags=["approval-links"], dependencies=[Depends(refuse_api_key), Depends(require_auth)])


class LinkBody(BaseModel):
    """``lookup`` body: the one-time token from the link's fragment."""

    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=200)


class ResolveBody(LinkBody):

    choice_ids: List[str] = Field(min_length=1, max_length=50)
    text: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    typed: Optional[str] = Field(default=None, max_length=1000)


def _refused(exc: LinkError) -> HTTPException:
    return api_error(409, exc.code, None, code_seen=exc.code)


async def _current_item(request: Request, link: LinkRecord, store: owner_link.LinkStore, token: str) -> dict:
    inbox = getattr(request.app.state, "approvals_inbox", None)
    items = await inbox.list_items() if inbox is not None else []
    for item in items:
        if item.get("id") == link.item_id and str(item.get("fingerprint") or item["id"]) == link.fingerprint:
            return item
    store.revoke_items([link.item_id])
    raise api_error(409, "approval_stale", None, item=link.item_id)


@router.post("/lookup")
async def lookup_link(request: Request, body: LinkBody) -> dict:
    """What the link's approval is and its real choices, without using the link.

    Output: {approval_id, kind, agent (who asks), target (the session an agent action acts on), project, question, body (the full
    arguments or dialog text), cut (the body has text missing), display, choices}. Raises 409 with a code (link_used, link_expired, link_revoked,
    link_unknown, approval_stale).
    """
    store = owner_link.get_store()
    try:
        link = store.peek(body.token)
    except LinkError as exc:
        raise _refused(exc) from exc
    item = await _current_item(request, link, store, body.token)
    return {"approval_id": item["id"], "kind": item.get("kind"), "agent": owner_link.requester_of(item),
            "target": item.get("session_name") if item.get("source") == "agent_action" else None,
            "body": item.get("body") or "", "cut": owner_link.is_cut(item.get("body")), "display": item.get("display"),
            "project": item.get("project"), "question": item.get("question") or item.get("summary"),
            "choices": owner_link.choices_for(item), "multi_select": bool(item.get("multi_select")),
            "confirm_text": item.get("confirm_text")}


def _dialog_choice(item: dict, ids: List[str], text: Optional[str]) -> AnswerChoice:
    if len(ids) == 1 and ids[0] in (owner_link.CHOICE_APPROVE, owner_link.CHOICE_DENY):
        return AnswerChoice(plain="yes" if ids[0] == owner_link.CHOICE_APPROVE else "no")
    if ids == [owner_link.CHOICE_CANCEL]:
        return AnswerChoice(dismiss=True)
    if ids == [owner_link.CHOICE_OTHER] and text:
        return AnswerChoice(other=text)
    options = item.get("options") or []
    labels = []
    for cid in ids:
        if not cid.startswith(owner_link.OPTION_PREFIX) or not cid[len(owner_link.OPTION_PREFIX):].isdigit():
            raise UnknownChoiceError(cid)
        index = int(cid[len(owner_link.OPTION_PREFIX):])
        if index >= len(options):
            raise UnknownChoiceError(cid)
        labels.append(str(options[index]))
    if len(set(ids)) != len(ids) or (len(labels) > 1 and not item.get("multi_select")):
        raise InvalidPickError("pick")
    return AnswerChoice(options=labels) if item.get("multi_select") else AnswerChoice(option=labels[0])


@router.post("/resolve")
async def resolve_link(request: Request, body: ResolveBody) -> dict:
    """Use the link: carry out the picked choice on its one approval, once.

    Description: peeks, re-checks the item is still waiting with the same fingerprint, then consumes the link BEFORE acting, so a
      second click or a replay finds it used. A choice id not in the server's current list is 422 and the link stays live.
    Output: {resolved: true, approval_id, kind, choice}. Raises 409 (dead link or stale item), 422 (bad pick).
    """
    store = owner_link.get_store()
    try:
        link = store.peek(body.token)
    except LinkError as exc:
        raise _refused(exc) from exc
    item = await _current_item(request, link, store, body.token)
    ids = body.choice_ids
    try:
        if not set(ids) <= {c["id"] for c in owner_link.choices_for(item)}:
            raise UnknownChoiceError("not offered")
        if item["source"] == "agent_action":
            if len(ids) != 1:
                raise InvalidPickError("one choice")
            decision = ids[0] == owner_link.CHOICE_APPROVE
            if decision:
                typed_confirm.check(item.get("confirm_text"), body.typed)
        else:
            choice = _dialog_choice(item, ids, body.text)
    except typed_confirm.ConfirmationMismatch as exc:
        raise api_error(422, "typed_confirmation_mismatch", exc, item=link.item_id) from exc
    except ValueError as exc:
        raise api_error(422, "approval_choice_invalid", exc, item=link.item_id) from exc
    try:
        store.consume(body.token)
    except LinkError as exc:
        raise _refused(exc) from exc
    logger.info("approval_link_resolved", item=link.item_id, kind=item.get("kind"), choice=ids[0] if len(ids) == 1 else "multi", via="owner_link")
    if item["source"] == "agent_action":
        await agent_action_routes._decide(item["id"], decision, body.typed if decision else None)
    else:
        await session_dialog_routes.answer_session_dialog(
            request, str(item["session_id"]), DialogAnswerRequest(fingerprint=link.fingerprint, choice=choice))
    return {"resolved": True, "approval_id": item["id"], "kind": item.get("kind"), "choice": ids}
