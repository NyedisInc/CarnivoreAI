
from __future__ import annotations

from typing import Any, Optional

import structlog
from fastapi.responses import JSONResponse

from src.core.launch_profiles import resume_origin
from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved
from src.core.launch_profiles.resume_refusal import ResumePrefixRefused
from src.core.mcp import pending

logger = structlog.get_logger()

ACTION = "approve_resume_prefix"


def raise_card(prefix: str) -> Optional[str]:
    async def execute() -> dict:
        from src.api import launch_profiles_routes  # noqa: PLC0415

        block = await launch_profiles_routes.approve_resume_prefix(launch_profiles_routes.ResumePrefixBody(prefix=prefix))
        text = f"{prefix} may now resume sessions on this computer; wake or restart the session again to resume it"
        return {"content": [{"type": "text", "text": text}], "approved_resume_prefixes": block["approved_resume_prefixes"]}

    plain = (f"let {prefix} resume sessions on this computer. approve it, then wake or restart the session again to resume it; "
             f"deny and sessions that need {prefix} to resume stay as they are")
    try:
        item = pending.get_store().create(
            caller_session_id="", caller_tmux="", target_session_id="", target_tmux="",
            action=ACTION, args_summary=f"approve resume command prefix {prefix} on this computer", execute=execute,
            args={"prefix": prefix}, beast_eligible=False, extra={"plain": plain, "target_name": ""})
    except pending.PendingLimitError as exc:
        logger.warning("resume_prefix_card_not_raised", prefix=prefix, error=str(exc))
        return None
    logger.info("resume_prefix_card_raised", id=item.id, prefix=prefix)
    return item.id


def describe(exc: ResumePrefixNotApproved) -> dict:
    store, prefix = pending.get_store(), exc.prefix
    owner = resume_origin.owner_click()
    waiting = store.find_pending(ACTION, {"prefix": prefix})
    denied = waiting is None and exc.ask and not owner and store.owner_denied(ACTION, {"prefix": prefix})
    approval_id = waiting.id if waiting is not None else (raise_card(prefix) if exc.ask and not denied else None)
    head = f"not resumed: {prefix} is not approved to resume sessions on this computer. "
    then = "then try again" if owner else "then the owner must wake or restart the session"
    if approval_id:
        detail = head + f"approve the card in approvals, {then}"
    elif denied:
        detail = head + "the owner denied it recently, so no new card was raised; the owner can wake or restart the session to ask again"
    elif exc.ask:
        detail = head + "the approvals inbox is full, so no card could be raised; clear a waiting item, or approve it with POST /api/v1/launch-profiles/resume-prefixes"
    else:
        detail = head + "no approval card is waiting; approve it with POST /api/v1/launch-profiles/resume-prefixes, or wake or restart the session to raise one"
    return {"code": "resume_prefix_not_approved", "prefix": prefix, "detail": detail,
            "approve": "POST /api/v1/launch-profiles/resume-prefixes", "approval_id": approval_id}


async def tool_refusal(exc: ResumePrefixNotApproved) -> str:
    body = describe(exc)
    return f"refused (409): {body['code']}: {body['detail']}"


async def refused(_request: Any, exc: ResumePrefixNotApproved) -> JSONResponse:
    return JSONResponse(status_code=409, content=describe(exc))


async def refused_http(_request: Any, exc: ResumePrefixRefused) -> JSONResponse:
    return JSONResponse(status_code=409, content=exc.detail)
