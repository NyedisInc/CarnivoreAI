
import asyncio

from fastapi import APIRouter, Depends, Query, Request

from src.api.auth import require_auth
from src.core.attention.diagnostics import AttentionDiagnostics
from src.core.screens.models import NewScreenList, NewScreenRow
from src.core.screens.store import MAX_ENTRIES, list_screens
from src.core.state_audit.models import StateAuditReport
from src.core.state_audit.store import MAX_DAYS_READ

router = APIRouter(tags=["attention"])


@router.get("/sessions/attention", dependencies=[Depends(require_auth)], response_model=AttentionDiagnostics)
async def attention_diagnostics(request: Request) -> AttentionDiagnostics:
    """Return observation age and decision metadata without capturing a pane."""
    watcher = getattr(request.app.state, "attention_watcher", None)
    return AttentionDiagnostics(
        available=watcher is not None,
        observations=watcher.diagnostics() if watcher is not None else [],
    )


@router.get("/sessions/attention/new-screens", dependencies=[Depends(require_auth)], response_model=NewScreenList)
async def attention_new_screens(request: Request, limit: int = Query(50, ge=1, le=MAX_ENTRIES)) -> NewScreenList:
    """Screens a reader looked at and could not name, as skeletons (paths, emails, tokens and numbers replaced), newest first.

    Description: kept on this computer only, never sent across the Pack; capped at 200 skeletons and 30 days. Listing them
      reads one small sqlite file. Nothing is captured, pressed or answered by this route.
    Inputs: limit (int, 1 to 200, default 50). Output: NewScreenList; ``available`` is false before the watcher starts.
    Example: GET /api/v1/sessions/attention/new-screens?limit=10
    """
    path_of = getattr(request.app.state, "new_screens_path", None)
    if path_of is None:
        return NewScreenList(available=False, screens=[])
    rows = await asyncio.to_thread(list_screens, path_of(), limit)
    return NewScreenList(available=True, screens=[NewScreenRow(**row) for row in rows])


@router.get("/sessions/attention/state-audit", dependencies=[Depends(require_auth)], response_model=StateAuditReport)
async def attention_state_audit(request: Request, days: int = Query(7, ge=1, le=MAX_DAYS_READ)) -> StateAuditReport:
    """Why lights say what they say: per UTC day, how many watcher observations had each (state, reason, tier, family).

    Description: counts cover every family and every observation (two seconds apart per session), not only paired Claude
      sessions. ``open_unknown`` lists the sessions on ``unknown`` right now. Reads memory plus one small sqlite file; no pane is captured.
    Inputs: days (int, 1 to 30, default 7). Output: StateAuditReport; ``available`` is false when no audit runs.
    Example: GET /api/v1/sessions/attention/state-audit?days=3
    """
    held = getattr(request.app.state, "state_audit", None)
    if held is None:
        return StateAuditReport(available=False, days=[], open_unknown=[])
    audit, path_of = held
    report = await asyncio.to_thread(audit.report, days, path_of())
    return StateAuditReport(available=True, **report)
