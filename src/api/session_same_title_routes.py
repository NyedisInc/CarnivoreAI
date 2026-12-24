
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from src.api.auth import require_auth
from src.api.error_response import api_error
from src.config import settings
from src.core.sessions.same_title import StoppedMatch, stopped_same_title

router = APIRouter(tags=["sessions"])


class SameTitleMatch(BaseModel):
    """One stopped session that shares the asked title and folder."""

    session_uuid: str = Field(..., description="the durable key the reopen path (POST /sessions/restart) takes")
    title: str
    tmux_session: Optional[str] = None
    agent_type: Optional[str] = None
    last_seen: Optional[str] = Field(None, description="when the row stopped, as stored")
    asleep: bool = Field(False, description="the row is asleep: reopen it through the wake route, not a restart")


class SameTitleResponse(BaseModel):
    """The stopped sessions that already carry this title in this folder."""

    matches: List[SameTitleMatch]


def _db_exists(path: Path) -> bool:
    return path.exists()


@router.get(
    "/sessions/same-title",
    response_model=SameTitleResponse,
    dependencies=[Depends(require_auth)],
)
async def same_title_sessions(
    request: Request,
    working_dir: str = Query(..., description="the folder the new session would start in"),
    title: str = Query(..., description="the title the new session would carry"),
) -> SameTitleResponse:
    """List stopped, non-archived sessions with this title in this folder.

    Description: read-only; empty while the last tmux probe is not healthy.
    Inputs: working_dir (str); title (str), both query parameters.
    Output: SameTitleResponse.
    Raises: HTTPException 503 when the datastore is unreadable.
    """
    from src.core.db import DatastoreUnreadableError, db_path_for

    if request.app.state.services.probe_health.health.ok is not True:
        return SameTitleResponse(matches=[])
    db_path = db_path_for(settings.get_state_dir())
    if not _db_exists(db_path):
        return SameTitleResponse(matches=[])
    try:
        found: List[StoppedMatch] = await run_in_threadpool(stopped_same_title, db_path, working_dir, title)
    except DatastoreUnreadableError as exc:
        raise api_error(503, "datastore_unavailable", exc, step="_read") from exc
    return SameTitleResponse(
        matches=[SameTitleMatch(**vars(m)) for m in found]
    )
