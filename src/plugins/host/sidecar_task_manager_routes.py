
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from src.api.auth import require_auth
from src.plugins.host import runtime, sidecar_routes
from src.plugins.host.peer_refusal import refuse_peer_token_writes
from src.plugins.host.run_capability import RunCapabilityError, Runs
from src.plugins.host.sidecar_tm_answers import ALREADY_ANSWERED, NOT_CLAIMED, OPTION_MAX
from src.plugins.host.sidecar_task_manager import COMMAND_ACTION_METHOD, COMMAND_ACTION_SERVICE, SERVICE_CALL, contract_params, parse_command_answer
from src.plugins.runtime import create_params, frames, guards
from src.plugins.runtime.process import REQUEST_TIMEOUT, ProcessEnded

logger = structlog.get_logger()

router = APIRouter(dependencies=[Depends(refuse_peer_token_writes), Depends(require_auth)], tags=["cplugs"])
TEXT_MAX = 8000


class CommandActionBody(BaseModel):
    """The owner's click on a plugin's command box button."""

    model_config = ConfigDict(extra="forbid")
    cplug_id: str = Field(min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=24)
    text: str = Field(min_length=1, max_length=TEXT_MAX)


def _live(request: Request) -> Any:
    live = runtime.host_for(request.app).sidecar_runtime()
    if live is None:
        raise sidecar_routes._error(503, "sidecar_runtime_unavailable", "the plugin runtime is not running")
    return live


@router.get("/cplug-owner/command-actions")
async def command_actions(request: Request) -> Dict[str, Any]:
    """Every running sidecar's command actions (``[]`` with no runtime). Output: ``{actions: [{cplug_id, name, unverified, id, label, starts_with, contains}]}``."""
    live = runtime.host_for(request.app).sidecar_runtime()
    return {"actions": live.task_manager.command_actions() if live is not None else []}


async def _ask(proc: Any, cplug_id: str, params: Dict[str, Any]) -> Dict[str, Any]:
    try:
        result = await proc.request(SERVICE_CALL, contract_params(COMMAND_ACTION_SERVICE, COMMAND_ACTION_METHOD, params), timeout=REQUEST_TIMEOUT)
        return dict(parse_command_answer(result))
    except asyncio.TimeoutError as exc:
        raise sidecar_routes._error(504, "cplug_timeout", f"{cplug_id} did not answer in {int(REQUEST_TIMEOUT)} seconds") from exc
    except ProcessEnded as exc:
        if exc.reason == "plugin_error":
            raise sidecar_routes._error(502, "plugin_error", f"{cplug_id} could not handle the click") from exc
        raise sidecar_routes._error(409, "cplug_not_running", f"{cplug_id} stopped ({exc.reason})") from exc
    except (frames.FrameViolation, ValueError) as exc:
        raise sidecar_routes._error(502, "bad_plugin_response", f"{cplug_id} answered the click with something the host refuses") from exc


@router.post("/cplug-owner/command-action")
async def command_action(body: CommandActionBody, request: Request) -> Dict[str, Any]:
    """The owner clicked a plugin's command box button. Output: ``{run: RunInfo | None, notice: str | None, open: "tab" | None}``.

    ``open`` is the plugin's own request that the page open its sidebar tab (#3386), passed through untouched.

    Raises: 404 ``cplug_unknown`` (no such running action); 400 ``not_claimed`` (the text is not one the action declared); 409 ``cplug_disabled``,
    ``cplug_not_running``; 403 ``not_granted`` / ``permission_denied`` (a run without ``sessions.run_hidden``, or not sideloaded); 504, 502.
    """
    live = _live(request)
    decl = live.task_manager.action(body.cplug_id, body.action)
    if decl is None:
        raise sidecar_routes._error(404, "cplug_unknown", "no such running command action")
    if not decl.claims(body.text):
        raise sidecar_routes._error(400, "not_claimed", "that command is not one this action claims")
    if not runtime.host_for(request.app).enabled(body.cplug_id):
        raise sidecar_routes._error(409, "cplug_disabled", f"turn {body.cplug_id} on first")
    proc = live.supervisor.process(body.cplug_id)
    if proc is None or proc.ended:
        raise sidecar_routes._error(409, "cplug_not_running", f"{body.cplug_id} is on but its process is not running")
    answer = await _ask(proc, body.cplug_id, {"action": body.action, "text": body.text})
    logger.info("cplug_command_action", cplug=body.cplug_id, action=body.action, runs=bool(answer.get("run")))
    run: Optional[Dict[str, Any]] = None
    if answer.get("run"):
        ctx = proc.spec.ctx
        try:
            if "sessions.run_hidden" not in ctx.granted:
                raise guards.Refused("not_granted", "sessions.run_hidden", {"permission": "sessions.run_hidden"})
            create_params.require_sideload(ctx.tier)
            run = (await live.runs.call(ctx, "start", answer["run"]))["run"]
            run = await Runs(ctx.plugin_id, request.app.state).get(run["id"])
        except guards.Refused as exc:
            raise sidecar_routes._refused_to_http(exc) from exc
        except RunCapabilityError as exc:
            raise sidecar_routes._error(409, exc.code, str(exc)) from exc
    return {"run": run, "notice": answer.get("notice"), "open": answer.get("open")}


class CommandAnswerBody(BaseModel):
    """One open command card answered as a running plugin (#3377)."""

    model_config = ConfigDict(extra="forbid")
    cplug_id: str = Field(min_length=1, max_length=64)
    item_id: int = Field(gt=0)
    question_id: int = Field(gt=0)
    option: str = Field(min_length=1, max_length=OPTION_MAX)


_ANSWER_STATUS = {NOT_CLAIMED: 403, ALREADY_ANSWERED: 409, "not_found": 404}


def _answer_error(exc: guards.Refused) -> HTTPException:
    status = _ANSWER_STATUS.get(exc.code)
    return sidecar_routes._error(status, exc.code, str(exc)) if status else sidecar_routes._refused_to_http(exc)


@router.get("/cplug-owner/command-questions")
async def command_questions(request: Request, cplug_id: str = Query(min_length=1, max_length=64)) -> Dict[str, Any]:
    """The open command cards a running plugin claims. Output: ``{questions: [{item_id, question_id, command, options}]}``.

    Raises: 403 ``not_claimed`` (no live command actions), 503 (no runtime, or the Task Manager is off).
    """
    try:
        return await _live(request).card_answers.questions(cplug_id)
    except guards.Refused as exc:
        raise _answer_error(exc) from exc


@router.post("/cplug-owner/command-answer")
async def command_answer(body: CommandAnswerBody, request: Request) -> Dict[str, Any]:
    """Answer one open command card as a running plugin. Output: ``{answered, item_id, question_id, option, message_id}``.

    Raises: 403 ``not_claimed``, 404 ``not_found``, 409 ``already_answered``, 400 ``invalid_params`` (an option the card does not offer), 503.
    """
    try:
        return await _live(request).card_answers.answer(body.cplug_id, body.item_id, body.question_id, body.option)
    except guards.Refused as exc:
        raise _answer_error(exc) from exc


@router.get("/cplug-owner/view-run")
async def view_run(request: Request, cplug_id: str = Query(min_length=1, max_length=64), view: str = Query(min_length=1, max_length=40)) -> Dict[str, Any]:
    """The run a plugin view's terminal block shows, as the owner's run row, or ``{run: null}``. Output: ``{run}``."""
    live = runtime.host_for(request.app).sidecar_runtime()
    run_id = live.runs.view_run(cplug_id, view) if live is not None else None
    if run_id is None:
        return {"run": None}
    try:
        return {"run": await Runs(cplug_id, request.app.state).get(run_id)}
    except RunCapabilityError as exc:
        if exc.code == "unknown_run":
            return {"run": None}
        raise HTTPException(status_code=503, detail={"code": exc.code, "detail": str(exc)}) from exc


__all__ = ["CommandActionBody", "CommandAnswerBody", "router"]
