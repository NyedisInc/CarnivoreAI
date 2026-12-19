
from __future__ import annotations

import asyncio
from typing import Any, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from src.api.error_response import log_failure, sentence_for
from src.api.peer_auth import require_peer_sessions
from src.core.session_rotate.jobs import STORE, JobStore
from src.core.session_rotate.live_ports import LivePorts
from src.core.session_rotate.machine import Clock, RotateRequest, preflight
from src.core.session_rotate.model import JOB_FAILED, JOB_RUNNING, MODE_FAST, RotateError, RotateJob, RotateTimings
from src.core.session_rotate.ports import RotatePorts

router = APIRouter()

SYNC_WAIT_S: float = 120.0
REFUSAL_STATUS = {"session_not_found": 404}


class RotateBody(BaseModel):
    """Body of the rotate route.

    Fields: handoff_path (a .md or .txt file inside the session's working folder, written within the last 15 minutes; omit to
      generate ``.claude/handoff-rotation-<date>-<time>.md``); wait (hold the answer until done, up to 120 s);
      mode ('fast' extracts deterministically server-side in <1s; 'full' asks the session to write a narrative and appends
      server-extracted factual grounding).
    """

    handoff_path: Optional[str] = Field(default=None, max_length=1000)
    wait: bool = False
    mode: Literal["fast", "full"] = MODE_FAST


class StepView(BaseModel):
    """One step of a job. Fields: name; ok (null while running); detail; elapsed_s."""

    name: str
    ok: Optional[bool] = None
    detail: str = ""
    elapsed_s: float = 0.0


class RotateJobView(BaseModel):
    """A rotation job as the API shows it. Fields mirror :class:`RotateJob`; ``steps`` lists every step so far."""

    job_id: str
    session_id: str
    status: str
    old_conversation_id: Optional[str] = None
    new_conversation_id: Optional[str] = None
    handoff_path: Optional[str] = None
    steps: List[StepView] = Field(default_factory=list)
    failed_step: Optional[str] = None
    code: Optional[str] = None
    message: Optional[str] = None
    recovery: List[str] = Field(default_factory=list)


def view_of(job: RotateJob) -> RotateJobView:
    return RotateJobView(
        job_id=job.job_id, session_id=job.session_id, status=job.status, old_conversation_id=job.old_conversation_id,
        new_conversation_id=job.new_conversation_id, handoff_path=job.handoff_path, failed_step=job.failed_step,
        code=job.code, message=job.message, recovery=list(job.recovery),
        steps=[StepView(name=s.name, ok=s.ok, detail=s.detail, elapsed_s=s.elapsed_s) for s in job.steps],
    )


def http_for(err: RotateError) -> HTTPException:
    status = REFUSAL_STATUS.get(err.code, 409)
    log_failure(status, err.code, err, step=err.step)
    step = err.step
    return HTTPException(status_code=status, detail={"code": err.code, "message": sentence_for(err.code, status), "step": step})


async def start_rotation(app_state: Any, session_id: str, body: RotateBody, *, self_rotation: bool = False, store: JobStore = STORE,
                         ports: Optional[RotatePorts] = None, timings: RotateTimings = RotateTimings(),
                         clock: Clock = Clock()) -> RotateJob:
    ports = ports or LivePorts(app_state, session_id)
    try:
        plan = await preflight(ports, RotateRequest(body.handoff_path, self_rotation, body.mode), timings, clock)
        job = store.open_job(session_id, plan.facts.tmux_name or session_id, "live local claude session at rest, handoff usable", clock.now())
        task = store.launch(ports, job, plan, timings, clock)
    except RotateError as err:
        raise http_for(err) from err
    if body.wait and not self_rotation:
        await asyncio.wait({task}, timeout=SYNC_WAIT_S)
    return job


@router.post("/sessions/{session_id}/rotate", response_model=RotateJobView, dependencies=[Depends(require_peer_sessions)])
async def rotate_session(request: Request, session_id: str, body: RotateBody, response: Response) -> RotateJobView:
    """Rotate one live local Claude session into a fresh conversation, continuing from a handoff.

    Description: see the module docstring. 200 when the job finished successfully inside the wait, 202 while it runs, 409 with
      the failing step when it stopped.
    Inputs: request; session_id; body (RotateBody); response.
    Output: RotateJobView. Raises: HTTPException 404 unknown session; 409 ``{code, message, step}``.
    Example: POST /api/v1/sessions/ses_abc/rotate {"wait": true}
    """
    job = await start_rotation(request.app.state, session_id, body)
    if job.status == JOB_FAILED:
        raise HTTPException(status_code=409, detail={"code": job.code, "message": job.message, "step": job.failed_step,
                                                      "job": view_of(job).model_dump()})
    response.status_code = 202 if job.status == JOB_RUNNING else 200
    return view_of(job)


@router.get("/sessions/{session_id}/rotate/{job_id}", response_model=RotateJobView, dependencies=[Depends(require_peer_sessions)])
async def rotate_status(request: Request, session_id: str, job_id: str) -> RotateJobView:
    """The state of one rotation job: its steps so far, the ids once known, and the failing step when it stopped.

    Inputs: request; session_id (str, any id shape of the session); job_id (str). Output: RotateJobView. Raises: HTTPException 404 when the job is unknown or belongs to another session.
    Example: GET /api/v1/sessions/ses_abc/rotate/3f9c...
    """
    job = STORE.get(job_id)
    info = await request.app.state.session_manager.get_session_info(session_id) if job is not None else None
    stored_name = info.tmux_session if info is not None else None
    if job is None or session_id != job.session_id and (stored_name is None or stored_name != job.lock_key):
        raise HTTPException(status_code=404, detail="No such rotation job for this session")
    return view_of(job)
