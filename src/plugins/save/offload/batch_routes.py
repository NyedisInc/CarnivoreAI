
from __future__ import annotations

import functools
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import structlog
from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, model_validator

from src.plugins.save.offload import batch as batch_mod
from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes, push, report, settings
from src.plugins.save.offload.eligibility import Evaluator, SessionVerdict
from src.plugins.save.offload.routes import open_install
from src.plugins.save.service import RUNTIME
from src.plugins.save.vault import constants as K
from src.plugins.sdk.blob_codec import Throttle

logger = structlog.get_logger()

RUNNER = batch_mod.BatchRunner()


def make_pace() -> Throttle:
    return Throttle(K.DUTY_CYCLE, K.SLICE_SECONDS)


class BatchBody(BaseModel):
    """How to start a batch."""

    max_sessions: Optional[int] = Field(None, description="how many of the oldest sessions this stage tries at most (Joe's stages: 10, then 50, then the rest); required unless session_uuids is given",
                                        ge=1, le=C.BATCH_MAX_SESSIONS)
    idle_days: int = Field(C.DEFAULT_IDLE_DAYS, description="a session must have been idle this many days (not applied to a named list)", ge=0, le=3650)
    session_uuids: Optional[List[str]] = Field(None, description="try exactly these sessions, in this order, and no others (#3460); each is still checked right before it moves",
                                               max_length=C.BATCH_MAX_SESSIONS)

    @model_validator(mode="after")
    def _names_a_stage(self) -> "BatchBody":
        if self.session_uuids is None and self.max_sessions is None:
            raise ValueError("give max_sessions (the oldest sessions) or session_uuids (these sessions)")
        return self


class ItemOut(BaseModel):
    """One attempted session."""

    session_uuid: str
    status: str = Field(description="offloaded | skipped | failed")
    code: str = Field("", description="why it was skipped or failed (a refusal code)")
    detail: str = ""
    conversations: int = 0
    bytes: int = 0


class BatchOut(BaseModel):
    """A batch and how far it is."""

    id: str
    state: str = Field(description="running | done | stopped | failed")
    max_sessions: int
    idle_days: int
    planned: int = Field(description="sessions this batch was asked to try")
    offloaded: int
    skipped: int
    failed: int
    bytes: int
    started_at: float
    finished_at: Optional[float] = None
    items: List[ItemOut]


def to_out(batch: batch_mod.Batch) -> BatchOut:
    return BatchOut(id=batch.id, state=batch.state, max_sessions=batch.max_sessions, idle_days=batch.idle_days, planned=batch.planned,
                    offloaded=batch.count(C.ITEM_OFFLOADED), skipped=batch.count(C.ITEM_SKIPPED), failed=batch.count(C.ITEM_FAILED), bytes=batch.bytes,
                    started_at=batch.started_at, finished_at=batch.finished_at, items=[ItemOut(**vars(i)) for i in batch.items])


def latest_out() -> Optional[BatchOut]:
    found = RUNNER.latest()
    return to_out(found) if found is not None else None


def _refusal(exc: HTTPException) -> batch_mod.StepResult:
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": str(exc.status_code), "detail": str(exc.detail)}
    code = C.CODE_UNKNOWN_SESSION if exc.status_code == 404 else str(detail.get("code", exc.status_code))
    return batch_mod.StepResult(False, code, str(detail.get("detail", "")), stuck=tuple(detail.get("stuck") or ()))


def offload_one(session_uuid: str, agent_bar: bool = False, idle_daily: bool = False, pinned: Optional[Sequence[str]] = None) -> batch_mod.StepResult:
    extra = () if pinned is None else (pinned,)
    try:
        out = offload_routes._run_if_enabled(session_uuid, False, agent_bar, idle_daily, *extra)
    except HTTPException as exc:
        return _refusal(exc)
    return batch_mod.StepResult(True, conversations=len(out.conversations), bytes=out.bytes)


def bad_targets(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": C.CODE_BAD_TARGETS, "detail": detail, "reasons": [], "stuck": []})


def clean_ids(values: Iterable[str], what: str) -> List[str]:
    out: List[str] = []
    for raw in values:
        text = str(raw).strip()
        if not text or len(text) > C.ID_MAX_LENGTH:
            raise bad_targets(f"each {what} must be 1 to {C.ID_MAX_LENGTH} characters")
        out.append(text)
    return list(dict.fromkeys(out))


def _ready_install(agent_only: bool = False) -> Tuple[Evaluator, report.Readiness]:
    evaluator, ready = open_install(agent_only)
    if not ready.ready:
        raise HTTPException(status_code=409, detail={"code": C.CODE_NOT_READY, "detail": "the install is not ready to offload: " + ", ".join(ready.blockers),
                                                     "reasons": list(ready.blockers), "stuck": []})
    return evaluator, ready


def _has_agy(verdict: SessionVerdict) -> bool:
    return any(c.family == "agy" for c in verdict.conversations)


def plan_verdicts(max_sessions: int, idle_days: int, agent_only: bool = False, skip_running: bool = False) -> List[SessionVerdict]:
    evaluator, ready = _ready_install(agent_only)
    if not agent_only and not skip_running:
        if C.AGY_IN_DAILY_RUNS:
            return list(report.build_page(evaluator, ready, idle_days, None, max_sessions).candidates)
        page = report.build_page(evaluator, ready, idle_days, None, C.BATCH_MAX_SESSIONS)
        return [v for v in page.candidates if not _has_agy(v)][:max_sessions]
    page = report.build_page(evaluator, ready, idle_days, None, C.BATCH_MAX_SESSIONS)
    mine = [v for v in page.candidates if not agent_only or (v.session_uuid in evaluator.lowered and evaluator.chains.sessions[v.session_uuid].asleep)]
    if skip_running:
        mine = [v for v in mine if not evaluator.live_holders(v)]
        if not C.AGY_IN_DAILY_RUNS:
            mine = [v for v in mine if not _has_agy(v)]
    return mine[:max_sessions]


def pinned_step(step: Callable[..., batch_mod.StepResult], verdicts: Sequence[SessionVerdict]) -> Callable[[str], batch_mod.StepResult]:
    pins = {v.session_uuid: [c.conversation_id for c in v.moving] for v in verdicts}
    return lambda session: step(session, pinned=pins[session])


def server_pins(named: Sequence[str]) -> Dict[str, List[str]]:
    try:
        evaluator, _ready = open_install()
    except HTTPException as exc:
        logger.warning("offload_named_pins_unread", status=exc.status_code)
        return {u: [] for u in named}
    verdicts = {u: evaluator.session(u) for u in named}
    return {u: [c.conversation_id for c in v.moving] if v is not None and v.offloadable else [] for u, v in verdicts.items()}


def named_verdicts(session_uuids: Sequence[str]) -> List[SessionVerdict]:
    ids = clean_ids(session_uuids, "session id")
    if not ids:
        raise bad_targets("name at least one session to offload")
    if len(ids) > C.BATCH_MAX_SESSIONS:
        raise bad_targets(f"at most {C.BATCH_MAX_SESSIONS} sessions in one batch")
    evaluator, _ = _ready_install()
    verdicts = [(u, evaluator.session(u)) for u in ids]
    problems = [(u, C.CODE_UNKNOWN_SESSION if v is None else C.CODE_NOT_ELIGIBLE, "no such session" if v is None else ", ".join(v.reasons) or "nothing to move")
                for u, v in verdicts if v is None or not v.offloadable]
    if problems:
        status = 404 if problems[0][1] == C.CODE_UNKNOWN_SESSION else 409
        raise HTTPException(status_code=status, detail={"code": problems[0][1], "detail": "; ".join(f"{u}: {why}" for u, _, why in problems),
                                                         "reasons": [why for _, _, why in problems], "stuck": []})
    return [v for _, v in verdicts if v is not None]


def resolve_stage(session_uuids: Optional[Sequence[str]], max_sessions: int, idle_days: int) -> List[SessionVerdict]:
    verdicts = named_verdicts(session_uuids) if session_uuids is not None else plan_verdicts(max_sessions, idle_days)
    if not verdicts:
        raise HTTPException(status_code=409, detail={"code": C.CODE_NOTHING_TO_OFFLOAD, "detail": f"no closed session idle {idle_days} days or more can be offloaded now",
                                                     "reasons": [], "stuck": []})
    return verdicts


def _launch(planned: List[str], max_sessions: int, idle_days: int, step: Callable[[str], batch_mod.StepResult]) -> BatchOut:
    try:
        batch = RUNNER.start(planned, step, max_sessions=max_sessions, idle_days=idle_days, pace=make_pace(), on_change=push.changed)
    except batch_mod.BatchBusy as exc:
        raise HTTPException(status_code=409, detail={"code": C.CODE_BATCH_BUSY, "detail": str(exc), "reasons": [], "stuck": []})
    logger.info("offload_batch_started", batch=batch.id, planned=batch.planned, max_sessions=max_sessions, idle_days=idle_days)
    push.changed()
    return to_out(batch)


def start_batch(max_sessions: Optional[int], idle_days: int, session_uuids: Optional[Sequence[str]] = None, pinned: Optional[Mapping[str, Sequence[str]]] = None) -> BatchOut:
    settings.require_enabled(RUNTIME.sources().state_dir)
    if session_uuids is not None:
        named = clean_ids(session_uuids, "session id")
        if not named or len(named) > C.BATCH_MAX_SESSIONS:
            raise bad_targets(f"name 1 to {C.BATCH_MAX_SESSIONS} sessions to offload")
        if pinned is not None and set(pinned) != set(named):
            raise bad_targets("the approved conversations do not match the named sessions")
        pins = pinned if pinned is not None else server_pins(named)
        return _launch(named, len(named), idle_days, lambda session: offload_one(session, pinned=pins[session]))
    if max_sessions is None:
        raise bad_targets("give max_sessions or session_uuids")
    planned = plan_verdicts(max_sessions, idle_days)
    return _launch([v.session_uuid for v in planned], max_sessions, idle_days, pinned_step(offload_one, planned))


def _start_daily(require: Callable[[Path], None], max_sessions: int, idle_days: int, step: Callable[[str], batch_mod.StepResult], agent_only: bool) -> Optional[BatchOut]:
    state_dir = RUNTIME.sources().state_dir
    settings.require_enabled(state_dir)
    require(state_dir)
    planned = plan_verdicts(max_sessions, idle_days, agent_only=agent_only, skip_running=True)
    if not planned:
        return None
    return _launch([v.session_uuid for v in planned], max_sessions, idle_days, pinned_step(step, planned))


def start_agent_daily() -> Optional[BatchOut]:
    return _start_daily(settings.require_agent_daily, C.AGENT_DAILY_MAX_SESSIONS, C.AGENT_ASLEEP_IDLE_DAYS, functools.partial(offload_one, agent_bar=True), agent_only=True)


def start_idle_daily() -> Optional[BatchOut]:
    return _start_daily(settings.require_idle_daily, C.IDLE_DAILY_MAX_SESSIONS, C.DEFAULT_IDLE_DAYS, functools.partial(offload_one, idle_daily=True), agent_only=False)


def read_batch(batch_id: str) -> BatchOut:
    found = RUNNER.get(batch_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"no batch {batch_id}")
    return to_out(found)


def stop_batch(batch_id: str) -> BatchOut:
    found = RUNNER.stop(batch_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"no batch {batch_id}")
    logger.info("offload_batch_stop_requested", batch=batch_id, state=found.state)
    return to_out(found)


def add_to(router: APIRouter) -> None:

    @router.post("/offload/batch", response_model=BatchOut)
    async def post_batch(body: BatchBody) -> BatchOut:
        """Start a staged bulk offload: the oldest idle sessions, or exactly the named session_uuids, one at a time, stopping at the first failure. 409 ``offload_disabled`` while the offload switch is off (the default)."""
        return await run_in_threadpool(start_batch, body.max_sessions, body.idle_days, body.session_uuids)

    @router.get("/offload/batch/{batch_id}", response_model=BatchOut)
    async def get_batch(batch_id: str) -> BatchOut:
        """A batch's progress and each session's outcome. Read only."""
        return read_batch(batch_id)

    @router.post("/offload/batch/{batch_id}/stop", response_model=BatchOut)
    async def post_batch_stop(batch_id: str) -> BatchOut:
        """End a running batch after the session in flight. The files of finished sessions stay offloaded; restore puts them back."""
        return stop_batch(batch_id)
