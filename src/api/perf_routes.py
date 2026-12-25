
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from src.api.auth import require_auth
from src.api.pack_removed_logins_routes import owner_only
from src.config import settings
from src.core.event_hub import get_hub
from src.core.perf_hooks import memory_report, sampler
from src.core.perf_hooks.monitor import PERF
from src.api.error_response import api_error

logger = structlog.get_logger()

router = APIRouter(prefix="/dev", tags=["dev"])


class PerfSwitch(BaseModel):
    """The body of `PUT /dev/perf`."""

    enabled: bool


class ProfileBody(BaseModel):
    """The body of `POST /dev/perf/profile`: the window, the tick rate, rows per table."""

    seconds: float = Field(default=30.0, ge=sampler.MIN_SECONDS, le=sampler.MAX_SECONDS)
    hz: int = Field(default=sampler.DEFAULT_HZ, ge=sampler.MIN_HZ, le=sampler.MAX_HZ)
    top: int = Field(default=sampler.DEFAULT_TOP, ge=1, le=sampler.MAX_TOP)


class MemoryBody(BaseModel):
    """The body of `POST /dev/perf/memory`: rows per table."""

    top: int = Field(default=sampler.DEFAULT_TOP, ge=1, le=sampler.MAX_TOP)


StepMs = Annotated[int, Field(ge=0, le=600_000)]


class SwitchRecord(BaseModel):
    """One timed switch. A closed vocabulary: any other field or word is refused, so no name, id or path can reach the log."""

    model_config = ConfigDict(extra="forbid", strict=True)

    what: Literal["agent", "layout", "new_agent_window", "question_card", "app_start"]
    how: Literal["sidebar", "keyboard", "link", "layout", "wake", "other"]
    details_ms: Optional[StepMs] = None
    box_ms: Optional[StepMs] = None
    socket_ms: Optional[StepMs] = None
    screen_ms: Optional[StepMs] = None
    history_ms: Optional[StepMs] = None
    history: Optional[Literal["gave_up"]] = None
    first_pane_ms: Optional[StepMs] = None
    last_pane_ms: Optional[StepMs] = None
    panes: Optional[StepMs] = None
    reused: Optional[StepMs] = None
    open_ms: Optional[StepMs] = None
    list_ms: Optional[StepMs] = None
    live_ms: Optional[StepMs] = None
    remote: Optional[bool] = None
    hidden: Optional[bool] = None
    abandoned: Optional[bool] = None


class SwitchBatch(BaseModel):
    """The body of `POST /dev/perf/switches`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    records: List[SwitchRecord] = Field(min_length=1, max_length=20)


def _state() -> Dict[str, Any]:
    return {
        "enabled": PERF.enabled,
        "configured": bool(settings.dev_perf_hooks),
        "sample": PERF.last_frame,
    }


def start_if_configured(app_state: Any) -> bool:
    if not settings.dev_perf_hooks:
        return False
    hub = get_hub(app_state)
    PERF.enable(hub.publish if hub else None)
    return True


@router.get("/perf", dependencies=[Depends(require_auth)])
async def get_perf() -> Dict[str, Any]:
    """Whether the hooks are on, and the most recent `perf.sample` frame."""
    return _state()


@router.put("/perf", dependencies=[Depends(require_auth)])
async def put_perf(body: PerfSwitch, request: Request) -> Dict[str, Any]:
    """Turn the hooks on or off now. Idempotent; not persisted across a restart."""
    if body.enabled:
        hub = get_hub(request.app.state)
        PERF.enable(hub.publish if hub else None)
    else:
        PERF.disable()
    logger.info("perf_hooks_switched", enabled=PERF.enabled)
    return _state()


@router.post("/perf/profile", dependencies=[Depends(require_auth)])
async def post_profile(body: ProfileBody) -> Dict[str, Any]:
    """Sample this server for `seconds` and answer where its CPU went. Blocks for the window.

    Inputs: body (ProfileBody). Output: the `sampler.run_profile` dict.
    Raises: HTTPException 409 while another profile runs.
    """
    try:
        return await sampler.profile(sampler.ProfileRequest(seconds=body.seconds, hz=body.hz, top=body.top))
    except sampler.ProfileBusyError as exc:
        raise api_error(409, "conflict", exc, step="post_profile") from exc


@router.post("/perf/memory", dependencies=[Depends(owner_only("memory_report_owner_only"))])
async def post_memory(body: MemoryBody) -> Dict[str, Any]:
    """What this server's memory holds, by module, named holder and type. Takes a few seconds on a large process.

    Inputs: body (MemoryBody). Output: the `memory_report.report` dict: names from the code, counts and bytes, never a value.
    Raises: HTTPException 409 while a profile or another report runs.
    """
    try:
        return await memory_report.report(body.top)
    except sampler.ProfileBusyError as exc:
        raise api_error(409, "conflict", exc, step="post_memory") from exc


@router.post("/perf/switches", status_code=204, dependencies=[Depends(owner_only("switch_timing_owner_only"))])
async def post_switches(body: SwitchBatch) -> None:
    """Write one `switch_timing` log line per record. Inputs: body (SwitchBatch). Output: none (204)."""
    for record in body.records:
        logger.info("switch_timing", **record.model_dump(exclude_none=True))
