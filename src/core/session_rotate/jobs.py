
from __future__ import annotations

import asyncio
import uuid
from collections import OrderedDict
from typing import Dict, Optional, Set

import structlog

from src.core.session_rotate import hold as rotation_hold
from src.core.session_rotate.machine import Clock, Plan, run_rotation
from src.core.session_rotate.model import (
    CODE_IN_PROGRESS, JOB_FAILED, JOB_RUNNING, STEP_PREFLIGHT, RotateError, RotateJob, RotateTimings, StepRecord,
)
from src.core.session_rotate.ports import RotatePorts

logger = structlog.get_logger()

MAX_JOBS = 50


class JobStore:

    def __init__(self, max_jobs: int = MAX_JOBS) -> None:
        self.max_jobs = max_jobs
        self.jobs: "OrderedDict[str, RotateJob]" = OrderedDict()
        self.active: Dict[str, str] = {}
        self.tasks: Set["asyncio.Task[RotateJob]"] = set()

    def get(self, job_id: str) -> Optional[RotateJob]:
        return self.jobs.get(job_id)

    def open_job(self, session_id: str, lock_key: str, preflight_detail: str, now: float) -> RotateJob:
        running = self.active.get(lock_key)
        existing = self.jobs.get(running) if running is not None else None
        if existing is not None and existing.status == JOB_RUNNING:
            raise RotateError(STEP_PREFLIGHT, CODE_IN_PROGRESS, f"a rotation of this session is already running (job {running})")
        job = RotateJob(job_id=uuid.uuid4().hex, session_id=session_id, started_at=now, lock_key=lock_key)
        job.steps.append(StepRecord(STEP_PREFLIGHT, True, preflight_detail))
        self.jobs[job.job_id] = job
        self.active[lock_key] = job.job_id
        self._trim()
        return job

    def _trim(self) -> None:
        for job_id in [j for j, job in self.jobs.items() if job.status != JOB_RUNNING]:
            if len(self.jobs) <= self.max_jobs:
                return
            evicted = self.jobs.pop(job_id)
            if self.active.get(evicted.lock_key) == job_id:
                del self.active[evicted.lock_key]

    def launch(self, ports: RotatePorts, job: RotateJob, plan: Plan, timings: RotateTimings, clock: Clock) -> "asyncio.Task[RotateJob]":
        if plan.facts.tmux_name and not rotation_hold.acquire(plan.facts.tmux_name, job.job_id):
            err = RotateError(STEP_PREFLIGHT, CODE_IN_PROGRESS, f"a rotation of this session already holds {plan.facts.tmux_name}")
            job.status, job.failed_step, job.code, job.message = JOB_FAILED, err.step, err.code, err.message
            if self.active.get(job.lock_key) == job.job_id:
                del self.active[job.lock_key]
            raise err
        ports.bind_job(job.job_id)
        task = asyncio.get_running_loop().create_task(run_rotation(ports, job, plan, timings, clock), name=f"rotate-{job.job_id[:8]}")
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task


STORE = JobStore()

