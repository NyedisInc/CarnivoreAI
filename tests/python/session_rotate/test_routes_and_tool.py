
from __future__ import annotations

import asyncio
import os

import pytest
from fastapi import HTTPException

from src.api import session_rotate_routes as routes
from src.core.mcp import tools
from src.core.mcp.registry import gates
from src.core.session_rotate.jobs import JobStore
from src.core.session_rotate.model import JOB_FAILED, JOB_RUNNING, JOB_SUCCEEDED
from tests.python.session_rotate.fakes import FAST, VALID_HANDOFF_TEXT, FakeClock, FakeSession


class _Manager:

    async def get_session_info(self, session_id):
        from types import SimpleNamespace
        return SimpleNamespace(tmux_session="carnivore_fake") if session_id in ("ses_fake", "carnivore_fake") else None


class _Request:

    from types import SimpleNamespace as _NS
    app = _NS(state=_NS(session_manager=_Manager()))


async def _start(session, clock, body, store, **kw):
    return await routes.start_rotation(None, "ses_fake", body, store=store, ports=session, timings=FAST, clock=clock.clock(), **kw)


def test_wait_true_returns_the_finished_job_with_both_conversation_ids(tmp_path):
    clock = FakeClock()
    session, store = FakeSession(working_dir=tmp_path, clock=clock), JobStore()

    async def go():
        job = await _start(session, clock, routes.RotateBody(wait=True), store)
        await asyncio.gather(*store.tasks)
        return job

    job = asyncio.run(go())
    view = routes.view_of(job)
    assert view.status == JOB_SUCCEEDED
    assert (view.old_conversation_id, view.new_conversation_id) == ("old-conv-0000", "new-conv-1111")
    assert view.handoff_path and view.steps[-1].name == "verify"


def test_a_preflight_refusal_is_a_409_with_the_step_and_opens_no_job(tmp_path):
    clock = FakeClock()
    session, store = FakeSession(working_dir=tmp_path, clock=clock, busy=True), JobStore()
    with pytest.raises(HTTPException) as caught:
        asyncio.run(_start(session, clock, routes.RotateBody(), store))
    assert caught.value.status_code == 409
    assert caught.value.detail == {"code": "session_busy", "message": caught.value.detail["message"], "step": "preflight"}
    assert store.jobs == {} and session.sent == []


def test_a_self_rotation_returns_a_running_job_at_once_and_finishes_in_the_background(tmp_path):
    clock = FakeClock()
    note = tmp_path / "mine.md"
    note.write_text(VALID_HANDOFF_TEXT)
    os.utime(note, (clock.t, clock.t))
    session, store = FakeSession(working_dir=tmp_path, clock=clock, busy=True, resting=False), JobStore()

    async def go():
        job = await _start(session, clock, routes.RotateBody(handoff_path="mine.md", wait=True), store, self_rotation=True)
        first = job.status
        session.busy, session.resting = False, True
        await asyncio.gather(*store.tasks)
        return first, job

    first, job = asyncio.run(go())
    assert first == JOB_RUNNING and job.status == JOB_SUCCEEDED, (job.failed_step, job.message)


def test_a_failure_in_the_background_shows_on_the_status_route_with_its_step(tmp_path, monkeypatch):
    clock = FakeClock()
    session, store = FakeSession(working_dir=tmp_path, clock=clock, clear_moves_id=False), JobStore()
    monkeypatch.setattr(routes, "STORE", store)

    async def go():
        job = await _start(session, clock, routes.RotateBody(), store)
        await asyncio.gather(*store.tasks)
        return job, await routes.rotate_status(_Request(), "ses_fake", job.job_id)

    job, view = asyncio.run(go())
    assert (view.status, view.failed_step) == (JOB_FAILED, "rebind")
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes.rotate_status(_Request(), "ses_other", job.job_id))
    assert caught.value.status_code == 404


def test_the_tool_is_registered_as_a_gated_write_with_a_short_description():
    assert "session_rotate" in tools.WRITE_TOOLS
    assert gates.gate_classes()["session_rotate"] == gates.ACT
    definition = next(d for d in tools.tool_definitions(None) if d["name"] == "session_rotate")
    assert len(definition["description"]) <= 400 and "target" in definition["inputSchema"]["properties"]
