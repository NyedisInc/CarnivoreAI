
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import threading

from fastapi import FastAPI
import pytest

from src.core.swarm.cards import port as card_port
from src.core.work import boot as work_boot
from src.core.work.importer import ready as work_ready
from src.plugins.host import runtime
from src.plugins import taskmanager as tm_plugin
from src.plugins.taskmanager.cards import policy as card_policy, tx as card_tx
from tests.python.cplugs.owner import turn_on


def test_ready_is_ready_tracks_ensure_forget_and_hold(tmp_path: Path) -> None:
    db = tmp_path / "carnivore.db"
    folder = tmp_path / "cplugs" / "taskmanager"
    assert work_ready.is_ready(db) is False
    work_ready.ensure(db, folder, tmp_path)
    assert work_ready.is_ready(db) is True
    work_ready.forget(db)
    assert work_ready.is_ready(db) is False
    work_ready.hold(db, "degraded")
    assert work_ready.is_ready(db) is False
    work_ready.forget(db)


@pytest.mark.asyncio
async def test_dealing_step_skips_projects_and_write_tx_once_done(tmp_path: Path, monkeypatch) -> None:
    work_boot.prepare(tmp_path, core_healthy=True)
    host = runtime.Host(tmp_path, FastAPI(), publish=lambda topic: None)
    turn_on(host)
    ctx = host.context("taskmanager", background=True)

    projects_calls = 0

    def list_projects(*, include_archived: bool = False, strict: bool = False):
        nonlocal projects_calls
        projects_calls += 1
        assert include_archived is True and strict is True
        return [{"id": 16, "name": "Demo"}]

    ctx.projects = SimpleNamespace(list=list_projects)
    assert await tm_plugin._dealing_step(ctx) is True
    assert projects_calls == 1

    def fail_projects(**_kw):
        raise AssertionError("ctx.projects.list must not run once cards_dealing_step is stored")

    def fail_write(*_a, **_kw):
        raise AssertionError("card_tx.write must not run once cards_dealing_step is stored")

    ctx.projects = SimpleNamespace(list=fail_projects)
    monkeypatch.setattr(card_tx, "write", fail_write)
    assert await tm_plugin._dealing_step(ctx) is False


@pytest.mark.asyncio
async def test_start_completes_under_saturated_executor_when_work_boot_ran(tmp_path: Path, monkeypatch) -> None:
    work_boot.prepare(tmp_path, core_healthy=True)
    host = runtime.Host(tmp_path, FastAPI(), publish=lambda topic: None)
    turn_on(host)

    gate = threading.Event()
    entered = threading.Event()
    loop = asyncio.get_running_loop()
    tiny_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="saturated-test")
    old_executor = getattr(loop, "_default_executor", None)
    loop.set_default_executor(tiny_pool)

    def hog() -> None:
        entered.set()
        gate.wait(timeout=10.0)

    hog_future = loop.run_in_executor(None, hog)
    assert entered.wait(timeout=2.0)

    dealing_ran = asyncio.Event()

    async def fake_housekeeping(_ctx):
        dealing_ran.set()

    monkeypatch.setattr(tm_plugin, "_run_housekeeping", fake_housekeeping)
    for mod in (tm_plugin.schedule, tm_plugin.conversation_release, tm_plugin.terminal_mirror,
                tm_plugin.turn_return, tm_plugin.nudge_scheduler, tm_plugin.push_delta):
        monkeypatch.setattr(mod, "start", lambda *_a, **_k: None)
        monkeypatch.setattr(mod, "stop", lambda *_a, **_k: None)

    ctx = host.context("taskmanager", background=True)
    try:
        await asyncio.wait_for(tm_plugin._start(ctx), timeout=1.0)
        assert card_port.get() is not None
        await asyncio.wait_for(dealing_ran.wait(), timeout=1.0)
    finally:
        await tm_plugin._stop(ctx)
        gate.set()
        await hog_future
        if old_executor is not None:
            loop.set_default_executor(old_executor)
        else:
            loop._default_executor = None
        tiny_pool.shutdown(wait=True)


@pytest.mark.asyncio
async def test_housekeeping_runs_dealing_step_on_fresh_store(tmp_path: Path, monkeypatch) -> None:
    work_boot.prepare(tmp_path, core_healthy=True)
    host = runtime.Host(tmp_path, FastAPI(), publish=lambda topic: None)
    turn_on(host)
    ctx = host.context("taskmanager", background=True)
    ctx.projects = SimpleNamespace(list=lambda **_kw: [{"id": 42, "name": "Fresh"}])

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(tm_plugin.send_queue, "rearm_untold", noop)
    monkeypatch.setattr(tm_plugin.held_resume, "resume", noop)
    monkeypatch.setattr(tm_plugin.legacy_approvals, "retire", noop)
    monkeypatch.setattr(tm_plugin.task_sweep, "sweep_all", lambda *_a, **_k: None)

    await tm_plugin._run_housekeeping(ctx)
    with closing(tm_plugin.service.store(ctx)._connect(False)) as conn:
        assert card_policy.dealing_step_done(conn) is True
