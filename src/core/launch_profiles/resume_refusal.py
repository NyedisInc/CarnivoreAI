
from __future__ import annotations

import dataclasses
import functools
from typing import Any, Awaitable, Callable, Optional, TypeVar

from fastapi import HTTPException

from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved

CODE = "resume_prefix_not_approved"
_F = TypeVar("_F", bound=Callable[..., Awaitable[Any]])


class ResumePrefixRefused(HTTPException):

    def __init__(self, body: dict) -> None:
        super().__init__(status_code=409, detail=body)
        self.prefix = str(body.get("prefix") or "")


def refuse(exc: ResumePrefixNotApproved) -> ResumePrefixRefused:
    from src.api import resume_prefix_card  # noqa: PLC0415

    return ResumePrefixRefused(resume_prefix_card.describe(exc))


def approval_needed(exc: ResumePrefixNotApproved) -> dict:
    return {"prefix": exc.prefix, "detail": plain(exc), "approve": "POST /api/v1/launch-profiles/resume-prefixes"}


def annotate_preview(preview: Any, approval: Optional[dict]) -> Any:
    if not approval:
        return preview
    from src.core.session_resume_target import CONVERSATION_UNKNOWN  # noqa: PLC0415

    said = (f"restarting resumes its conversation with {approval['prefix']}, which is not approved on this computer yet: "
            "the restart asks the owner to approve it")
    return dataclasses.replace(preview, resume_approval=approval,
                               projected=dataclasses.replace(preview.projected, detail=said, conversation=CONVERSATION_UNKNOWN))


def notify(exc: ResumePrefixNotApproved) -> str:
    return plain(refuse(exc))


def plain(exc: Any) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        return str(detail.get("detail") or CODE)
    return f"not resumed: {getattr(exc, 'prefix', '') or 'the resume command'} is not approved to resume sessions on this computer"


def tool_text(exc: ResumePrefixRefused) -> str:
    return f"refused (409): {CODE}: {plain(exc)}"


def as_http(seam: _F) -> _F:
    @functools.wraps(seam)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await seam(*args, **kwargs)
        except ResumePrefixNotApproved as exc:
            raise refuse(exc) from exc

    return wrapper  # type: ignore[return-value]
