
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from src.api.auth import require_auth
from src.core.sessions_data import service
from src.core.sessions_data.model import SessionsDataAnswer

router = APIRouter(tags=["sessions-data"], dependencies=[Depends(require_auth)])


@router.get("/sessions/data", response_model=SessionsDataAnswer)
async def get_sessions_data(request: Request, fresh: bool = Query(False, description="skip the five second cache")) -> SessionsDataAnswer:
    """Every project and session on this computer with its data facts, and the totals.

    Inputs: fresh (bool, skip the short cache). Output: SessionsDataAnswer (projects with nested sessions, summary, ``save_available``). Raises: HTTPException 503 (the stored rows cannot be read).
    Example: GET /api/v1/sessions/data
    """
    return await service.get_answer(request.app.state, fresh=fresh)
