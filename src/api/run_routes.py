
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from src.api.auth import require_auth
from src.api.error_response import refusal_error
from src.core.runs.service import OWNER, RunRefused, RunService
from src.core.runs.store import RunRecord
from src.models import RunInfo, RunList, StartRunRequest

router = APIRouter(tags=["runs"])


def service_of(app_state: Any) -> RunService:
    service = getattr(app_state, "run_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail={"code": "not_ready", "detail": "run terminals are not ready yet"})
    return service


def refusal(exc: RunRefused) -> HTTPException:
    return refusal_error(exc)


def shape(service: RunService, run: RunRecord) -> RunInfo:
    attachable = service.attachable(run)
    session = service.manager._registry.get_session(str(run.session_id)) if attachable else None
    closes_at = run.ended_at + service.linger_seconds if attachable and run.ended_at is not None else None
    return RunInfo(**{k: v for k, v in run.to_dict().items() if k in RunInfo.model_fields},
                   attachable=attachable, session=session, closes_at=closes_at)


@router.post("/runs", response_model=RunInfo, status_code=201, dependencies=[Depends(require_auth)])
async def start_run(request: Request, body: StartRunRequest) -> RunInfo:
    """Start one command in a hidden run terminal on this computer (the owner starts it).

    Inputs: body (StartRunRequest). Output: RunInfo (201) with ``session_id`` for ``/ws/terminal``.
    Raises: 400 bad_command; 409 folder_missing; 500 start_failed; 503 tmux_missing, not_ready.
    """
    service = service_of(request.app.state)
    try:
        run = await service.start(command=body.command, working_dir=body.working_dir, started_by=OWNER, label=body.label)
    except RunRefused as exc:
        raise refusal(exc) from exc
    return shape(service, run)


@router.get("/runs", response_model=RunList, dependencies=[Depends(require_auth)])
async def list_runs(request: Request, limit: int = Query(100, ge=1, le=500),
                    started_by: Optional[str] = Query(None, max_length=80)) -> RunList:
    """The run log, newest first. Inputs: limit (1..500); started_by (owner or plugin:<id>). Output: RunList.

    Raises: 503 log_unreadable, not_ready.
    """
    service = service_of(request.app.state)
    try:
        runs = await service.list(limit=limit, started_by=started_by)
    except RunRefused as exc:
        raise refusal(exc) from exc
    return RunList(runs=[shape(service, r) for r in runs])


@router.get("/runs/{run_id}", response_model=RunInfo, dependencies=[Depends(require_auth)])
async def get_run(request: Request, run_id: str) -> RunInfo:
    """One run. Inputs: run_id (str). Output: RunInfo. Raises: 404 unknown_run; 503 log_unreadable, not_ready."""
    service = service_of(request.app.state)
    try:
        return shape(service, await service.get(run_id))
    except RunRefused as exc:
        raise refusal(exc) from exc


@router.post("/runs/{run_id}/stop", response_model=RunInfo, dependencies=[Depends(require_auth)])
async def stop_run(request: Request, run_id: str) -> RunInfo:
    """Stop a live run now. Inputs: run_id (str). Output: RunInfo (``stopped``).

    Raises: 404 unknown_run; 409 not_running; 503 not_ready.
    """
    service = service_of(request.app.state)
    try:
        return shape(service, await service.stop(run_id))
    except RunRefused as exc:
        raise refusal(exc) from exc
