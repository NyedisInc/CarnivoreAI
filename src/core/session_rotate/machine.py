
from __future__ import annotations

import asyncio
import inspect
import os
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

import structlog

from src.core.agent_families import DEFAULT_FAMILY
from src.core.session_rotate import extract as extract_mod
from src.core.session_rotate import handoff as handoff_mod
from src.core.session_rotate import hold as rotation_hold
from src.core.session_rotate.journal import InflightRecord
from src.core.session_rotate.model import (
    CODE_BUSY, CODE_IO, CODE_NO_CONVERSATION, CODE_NO_WORKDIR, CODE_NOT_CLAUDE, CODE_NOT_LIVE, CODE_NOT_TAKEN,
    CODE_NOT_FOUND, CODE_REMOTE, CODE_SELF_NEEDS_HANDOFF, CODE_SEND_REFUSED, CODE_SHUTTING_DOWN, CODE_TIMEOUT,
    JOB_FAILED, JOB_SUCCEEDED, MODE_FAST, MODE_FULL, STEP_CLEAR, STEP_HANDOFF, STEP_POINTER, STEP_PREFLIGHT,
    STEP_QUIET, STEP_REBIND, STEP_RECORD, STEP_TURN_END, STEP_VERIFY, RotateError, RotateJob, RotateTimings, StepRecord,
)
from src.core.session_rotate.ports import (
    SEND_CLEAR, SEND_HANDOFF_ASK, SEND_POINTER, RotatePorts, SendRefused, SessionFacts,
)

logger = structlog.get_logger()

CLEAR_COMMAND = "/clear"


@dataclass(frozen=True)
class Clock:

    now: Callable[[], float] = time.time
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep


@dataclass(frozen=True)
class RotateRequest:

    handoff_path: Optional[str] = None
    self_rotation: bool = False
    mode: str = MODE_FAST


@dataclass
class Plan:

    facts: SessionFacts
    handoff: Path
    ask_session: bool
    started_at: float
    transcript: Optional[Path] = field(default=None)
    mode: str = MODE_FAST
    extract_server: bool = False
    self_rotation: bool = False


async def preflight(ports: RotatePorts, request: RotateRequest, timings: RotateTimings, clock: Clock = Clock()) -> Plan:
    started = clock.now()
    facts = await ports.facts()
    if facts is None:
        raise RotateError(STEP_PREFLIGHT, CODE_NOT_FOUND, "no such session")
    if facts.remote:
        raise RotateError(STEP_PREFLIGHT, CODE_REMOTE, "rotate is local only: call it on the computer that owns the session")
    if facts.family != DEFAULT_FAMILY:
        raise RotateError(STEP_PREFLIGHT, CODE_NOT_CLAUDE, "rotation is only offered for a claude session")
    if not facts.live:
        raise RotateError(STEP_PREFLIGHT, CODE_NOT_LIVE, "the session's pane is not a live agent pane")
    if not facts.working_dir:
        raise RotateError(STEP_PREFLIGHT, CODE_NO_WORKDIR, "the session has no working folder to hold a handoff")
    if not facts.conversation_id:
        raise RotateError(STEP_PREFLIGHT, CODE_NO_CONVERSATION, "the session has no bound conversation to rotate")
    if request.self_rotation and not request.handoff_path:
        raise RotateError(STEP_PREFLIGHT, CODE_SELF_NEEDS_HANDOFF, "a session rotating itself must write its handoff first and pass its path")
    if not request.self_rotation and not await ports.nothing_running():
        raise RotateError(STEP_PREFLIGHT, CODE_BUSY, "the session is not at rest with nothing running; wait until it is idle")
    if request.handoff_path:
        path = await asyncio.to_thread(handoff_mod.resolve_given_path, request.handoff_path, facts.working_dir)
        await asyncio.to_thread(handoff_mod.check_file, path, started - timings.given_file_window_s)
        return Plan(facts, path, False, started, mode=request.mode, extract_server=False, self_rotation=request.self_rotation)
    target = handoff_mod.default_handoff_path(facts.working_dir, datetime.fromtimestamp(started))
    if request.mode == MODE_FAST:
        return Plan(facts, target, False, started, mode=MODE_FAST, extract_server=True, self_rotation=False)
    return Plan(facts, target, True, started, mode=MODE_FULL, extract_server=False, self_rotation=False)


async def _poll(
    ok: Callable[[], Awaitable[bool]],
    wait_s: float,
    timings: RotateTimings,
    clock: Clock,
    *,
    interval_s: Optional[float] = None,
) -> bool:
    step_s = timings.poll_s if interval_s is None else interval_s
    deadline = clock.monotonic() + wait_s
    while True:
        if await ok():
            return True
        if clock.monotonic() >= deadline:
            return False
        await clock.sleep(step_s)


def _accepts_mode(send_fn: Any) -> bool:
    try:
        sig = inspect.signature(send_fn)
    except (TypeError, ValueError):
        return False
    return "mode" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


async def _call_send(ports: RotatePorts, text: str, mode: str) -> None:
    if _accepts_mode(ports.send):
        await ports.send(text, mode=mode)
    else:
        await ports.send(text)


async def _send(ports: RotatePorts, step: str, text: str, mode: str = SEND_HANDOFF_ASK) -> None:
    try:
        await _call_send(ports, text, mode)
    except SendRefused as refusal:
        raise RotateError(step, CODE_SEND_REFUSED, f"{refusal.code}: {refusal.message}") from refusal


def _step_seconds(job: RotateJob) -> Dict[str, float]:
    return {s.name: s.elapsed_s for s in job.steps}


class _Run:

    def __init__(self, ports: RotatePorts, job: RotateJob, plan: Plan, timings: RotateTimings, clock: Clock) -> None:
        self.ports, self.job, self.plan, self.t, self.clock = ports, job, plan, timings, clock
        self.old_transcript: Optional[Path] = None
        self.marker = f"rotation {job.job_id[:8]}"

    def _state_dir(self) -> Optional[Path]:
        fn = getattr(self.ports, "state_dir", None)
        return fn() if callable(fn) else None

    def _is_shutting_down(self) -> bool:
        fn = getattr(self.ports, "is_shutting_down", None)
        return bool(fn()) if callable(fn) else False

    async def _poke_watcher(self) -> None:
        fn = getattr(self.ports, "poke_watcher", None)
        if callable(fn):
            await fn()

    async def _write_inflight(self, record: InflightRecord) -> None:
        fn = getattr(self.ports, "write_inflight", None)
        if callable(fn):
            await fn(record)

    async def _delete_inflight(self) -> None:
        fn = getattr(self.ports, "delete_inflight", None)
        if callable(fn):
            await fn(self.job.job_id)

    async def handoff(self) -> str:
        if self.plan.extract_server:
            conv_id = self.plan.facts.conversation_id
            transcript = await self.ports.transcript_path(conv_id, self.plan.facts.working_dir) if conv_id else None
            now_epoch = self.clock.now()
            await asyncio.to_thread(
                extract_mod.write_fast_handoff,
                self.plan.handoff,
                working_dir=self.plan.facts.working_dir or "",
                transcript_path=transcript,
                conversation_id=conv_id,
                session_id=self.job.session_id,
                session_uuid=self.plan.facts.session_uuid,
                tmux_name=self.plan.facts.tmux_name,
                state_dir=self._state_dir(),
                generated_at=datetime.fromtimestamp(now_epoch, tz=timezone.utc),
            )
            await asyncio.to_thread(os.utime, self.plan.handoff, (now_epoch, now_epoch))
            floor = self.plan.started_at - self.t.clock_slack_s
            await asyncio.to_thread(handoff_mod.check_file, self.plan.handoff, floor, step=STEP_HANDOFF)
            return f"extracted {self.plan.handoff}"
        if not self.plan.ask_session:
            return f"using {self.plan.handoff}"
        await _send(self.ports, STEP_HANDOFF, handoff_mod.handoff_request_prompt(self.plan.handoff), SEND_HANDOFF_ASK)
        floor = self.plan.started_at - self.t.clock_slack_s

        async def written() -> bool:
            return await asyncio.to_thread(handoff_mod.file_ready, self.plan.handoff, floor)

        if not await _poll(written, self.t.handoff_wait_s, self.t, self.clock):
            raise RotateError(STEP_HANDOFF, CODE_TIMEOUT, f"the session did not write {self.plan.handoff} in time")
        return f"written {self.plan.handoff}"

    async def turn_end(self) -> str:
        seen = 0

        async def settled() -> bool:
            nonlocal seen
            seen = seen + 1 if await self.ports.is_resting() else 0
            return seen >= self.t.settle_polls

        if not await _poll(settled, self.t.turn_end_wait_s, self.t, self.clock):
            raise RotateError(STEP_TURN_END, CODE_TIMEOUT, "the session's turn did not end in time")
        return "turn ended"

    async def record(self) -> str:
        current = await self.ports.conversation_id()
        if not current:
            raise RotateError(STEP_RECORD, CODE_NO_CONVERSATION, "the session has no bound conversation now")
        self.job.old_conversation_id = current
        self.old_transcript = await self.ports.transcript_path(current, self.plan.facts.working_dir)
        window = self.t.clock_slack_s if (self.plan.ask_session or self.plan.extract_server) else self.t.given_file_window_s
        floor = self.plan.started_at - window
        await asyncio.to_thread(handoff_mod.check_file, self.plan.handoff, floor, step=STEP_RECORD)
        try:
            if self.plan.mode == MODE_FULL and self.plan.ask_session:
                await asyncio.to_thread(
                    extract_mod.append_grounding,
                    self.plan.handoff,
                    working_dir=self.plan.facts.working_dir or "",
                    transcript_path=self.old_transcript,
                    conversation_id=current,
                    session_id=self.job.session_id,
                    session_uuid=self.plan.facts.session_uuid,
                    state_dir=self._state_dir(),
                )
            await asyncio.to_thread(handoff_mod.append_previous, self.plan.handoff, current, self.old_transcript)
        except OSError as exc:
            raise RotateError(STEP_RECORD, CODE_IO, f"could not append to the handoff: {exc.strerror or exc}") from exc
        self.job.handoff_path = str(self.plan.handoff)
        return f"old {current}, file {self.old_transcript or 'not on disk'}"

    async def quiet(self) -> str:
        if not await _poll(self.ports.confirm_quiet_now, self.t.quiet_wait_s, self.t, self.clock):
            raise RotateError(STEP_QUIET, CODE_BUSY, "something started running; nothing was cleared")
        return "nothing running"

    async def clear(self) -> str:
        if self._is_shutting_down():
            raise RotateError(STEP_CLEAR, CODE_SHUTTING_DOWN, "server is shutting down; nothing was cleared")
        record = InflightRecord(
            job_id=self.job.job_id,
            session_id=self.job.session_id,
            tmux_name=self.plan.facts.tmux_name or "",
            session_uuid=self.plan.facts.session_uuid,
            handoff_path=str(self.plan.handoff),
            old_conversation_id=self.job.old_conversation_id or "",
            old_transcript=str(self.old_transcript) if self.old_transcript else None,
            marker=self.marker,
            started_at=self.job.started_at,
        )
        await self._write_inflight(record)
        try:
            await _call_send(self.ports, CLEAR_COMMAND, SEND_CLEAR)
        except SendRefused as refusal:
            self.job.cleared = not refusal.nothing_landed
            raise RotateError(STEP_CLEAR, CODE_SEND_REFUSED, f"{refusal.code}: {refusal.message}") from refusal
        self.job.cleared = True
        await self._poke_watcher()
        return "sent /clear"

    async def rebind(self) -> str:
        old = self.job.old_conversation_id

        async def moved() -> bool:
            now = await self.ports.conversation_id()
            if now and now != old:
                self.job.new_conversation_id = now
                return True
            return False

        if not await _poll(moved, self.t.rebind_wait_s, self.t, self.clock, interval_s=self.t.fast_poll_s):
            raise RotateError(STEP_REBIND, CODE_TIMEOUT, "the conversation id did not move after /clear; the pane may not have cleared")
        return f"new {self.job.new_conversation_id}"

    async def pointer(self) -> str:
        text = handoff_mod.pointer_prompt(self.plan.handoff, self.job.old_conversation_id or "", self.old_transcript, self.marker)
        deadline = self.clock.monotonic() + self.t.pointer_retry_s
        while True:
            try:
                await _call_send(self.ports, text, SEND_POINTER)
                return "sent pointer prompt"
            except SendRefused as refusal:
                if not refusal.nothing_landed or self.clock.monotonic() >= deadline:
                    raise RotateError(STEP_POINTER, CODE_SEND_REFUSED, f"{refusal.code}: {refusal.message}") from refusal
            await self.clock.sleep(self.t.poll_s)

    async def verify(self) -> str:
        new_id = self.job.new_conversation_id or ""

        async def took() -> bool:
            return await self.ports.prompt_took(new_id, self.marker, self.plan.facts.working_dir)

        if not await _poll(took, self.t.verify_wait_s, self.t, self.clock, interval_s=self.t.fast_poll_s):
            raise RotateError(STEP_VERIFY, CODE_NOT_TAKEN, "the new conversation did not show the pointer prompt")
        return "prompt is in the new conversation"

    async def execute(self) -> None:
        steps = [(STEP_HANDOFF, self.handoff)]
        if self.plan.ask_session or self.plan.self_rotation:
            steps.append((STEP_TURN_END, self.turn_end))
        steps.extend([
            (STEP_RECORD, self.record),
            (STEP_QUIET, self.quiet),
            (STEP_CLEAR, self.clear),
            (STEP_REBIND, self.rebind),
            (STEP_POINTER, self.pointer),
            (STEP_VERIFY, self.verify),
        ])
        for name, step in steps:
            record = StepRecord(name)
            self.job.steps.append(record)
            began = self.clock.monotonic()
            try:
                record.detail = await step()
                record.ok = True
            except RotateError as err:
                record.ok, record.detail = False, err.message
                raise
            finally:
                record.elapsed_s = round(self.clock.monotonic() - began, 3)


def _fail(job: RotateJob, err: RotateError) -> None:
    job.status, job.failed_step, job.code, job.message = JOB_FAILED, err.step, err.code, err.message
    logger.warning(
        "session_rotate_failed",
        job_id=job.job_id,
        session_id=job.session_id,
        step=err.step,
        code=err.code,
        step_seconds=_step_seconds(job),
    )


async def _recover(ports: RotatePorts, job: RotateJob, plan: Plan, run: "_Run", timings: RotateTimings, clock: Clock) -> None:
    text = f"rotation of {plan.facts.tmux_name or job.session_id} stopped at {job.failed_step}: {job.message}. Handoff: {job.handoff_path}"
    try:
        sent = await ports.notify_owner(text[:280])
    except OSError as exc:
        logger.warning("session_rotate_notify_failed", job_id=job.job_id, error=str(exc))
        sent = False
    job.recovery.append("owner notified" if sent else "owner notice not sent")
    prompt = handoff_mod.fallback_prompt(plan.handoff, job.old_conversation_id or "", run.old_transcript, run.marker, job.failed_step or "")
    deadline = clock.monotonic() + timings.pointer_retry_s
    while True:
        try:
            await _call_send(ports, prompt, SEND_POINTER)
            job.recovery.append("fallback pointer prompt sent")
            return
        except SendRefused as refusal:
            if not refusal.nothing_landed or clock.monotonic() >= deadline:
                job.recovery.append(f"fallback pointer prompt not sent: {refusal.code}")
                return
        await clock.sleep(timings.poll_s)


async def run_rotation(ports: RotatePorts, job: RotateJob, plan: Plan, timings: RotateTimings = RotateTimings(),
                       clock: Clock = Clock()) -> RotateJob:
    run = _Run(ports, job, plan, timings, clock)
    finished = False
    try:
        try:
            await run.execute()
        except RotateError as err:
            _fail(job, err)
        except OSError as exc:
            _fail(job, RotateError(job.steps[-1].name if job.steps else STEP_PREFLIGHT, CODE_IO, str(exc.strerror or exc)))
        else:
            job.status = JOB_SUCCEEDED
            logger.info(
                "session_rotate_done",
                job_id=job.job_id,
                session_id=job.session_id,
                old=job.old_conversation_id,
                new=job.new_conversation_id,
                step_seconds=_step_seconds(job),
            )
        if job.status == JOB_FAILED and job.cleared:
            await _recover(ports, job, plan, run, timings, clock)
        finished = True
    finally:
        if finished or not job.cleared:
            await run._delete_inflight()
        if plan.facts.tmux_name:
            rotation_hold.release(plan.facts.tmux_name, job.job_id)
        await ports.wake_held_deliveries()
    return job
