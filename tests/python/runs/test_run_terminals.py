
from __future__ import annotations

import asyncio
import shutil
import subprocess
from contextlib import closing
from types import SimpleNamespace

import pytest

from src.api.session_attach_routes import attachable_rows
from src.config import settings
from src.core.runs import script, watch
from src.core.runs.service import OWNER, RunService
from src.core.runs.store import EXITED, GONE, RUNNING, STOPPED, RunRecord
from src.core.session_manager import SessionManager
from tests.s7_helpers import migrated_connection
from tests.socket_guard import TEST_SOCKET_NAME

requires_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not on PATH")


def _tmux(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["tmux", "-L", TEST_SOCKET_NAME, *args], capture_output=True, text=True, check=False)


def _names() -> set:
    out = _tmux("list-sessions", "-F", "#{session_name}")
    return set(out.stdout.split()) if out.returncode == 0 else set()


async def _until(predicate, timeout: float = 10.0) -> bool:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return predicate()


@pytest.fixture
def world(tmp_path, monkeypatch):
    state, logs, folder = tmp_path / "state", tmp_path / "logs", tmp_path / "work dir"
    for d in (state, logs, folder):
        d.mkdir()
    monkeypatch.setattr(settings, "log_directory", str(logs))
    monkeypatch.setattr(settings, "state_dir_override", str(state))
    with closing(migrated_connection(state)):
        pass
    manager = SessionManager()
    service = RunService(manager, state, linger_seconds=0.2).install()
    try:
        yield SimpleNamespace(manager=manager, service=service, state=state, folder=str(folder))
    finally:
        _tmux("kill-server")


@requires_tmux
@pytest.mark.asyncio
async def test_a_run_is_hidden_from_every_listing_and_reaped_at_exit_with_the_log_written(world, monkeypatch):
    argvs: list = []
    real_exec = asyncio.create_subprocess_exec

    async def spy_exec(*argv, **kw):
        argvs.append([str(a) for a in argv])
        return await real_exec(*argv, **kw)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy_exec)
    secret = "sk-ant-api03-" + "x" * 90
    command = f"echo run-says-hello; echo {secret}; read -r _ < /dev/null; sleep 0.6; exit 7"
    run = await world.service.start(command=command, working_dir=world.folder, started_by=OWNER, label="probe")

    registry = world.manager._registry
    assert run.outcome == RUNNING and run.session_id in registry.sessions, "registered so /ws/terminal can attach"
    assert run.tmux_name in _names()
    assert run.session_id not in registry.listable_ids(), "hidden from the listing pass and the attention watcher"
    assert registry.hidden_kind(run.session_id) == "run"
    assert world.service.attachable(run)
    adoptable = [r.get("name") for r in await asyncio.to_thread(attachable_rows, world.manager, world.service)]
    assert run.tmux_name not in adoptable, "never offered for adoption"
    companions = await world.manager.companion_infos()
    assert run.session_id not in [i.session.id for i in companions], "never in the drawer's TERMINALS band"
    with closing(migrated_connection(world.state)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0, "a run never gets a sessions row"
    assert not any("run-says-hello" in " ".join(a) for a in argvs), "the command never rides on a tmux argv"

    assert await _until(lambda: world.service.store.get(run.id).outcome != RUNNING), "the end was recorded"
    done = world.service.store.get(run.id)
    assert done.outcome == EXITED and done.exit_code == 7
    assert "run-says-hello" in done.output_tail
    assert secret not in done.output_tail, "the tail is redacted before it is stored"

    assert await _until(lambda: run.tmux_name not in _names()), "reaped after the linger"
    assert await _until(lambda: run.session_id not in registry.sessions)
    assert not script.run_dir(world.state, run.id).exists(), "the command file is deleted with the run"
    assert run.id not in world.service.tasks


@requires_tmux
@pytest.mark.asyncio
async def test_a_stop_records_stopped_and_closes_the_pane(world):
    run = await world.service.start(command="echo still-going; sleep 30", working_dir=world.folder, started_by="plugin:handoff")
    assert await _until(lambda: "still-going" in _tmux("capture-pane", "-p", "-t", f"={run.tmux_name}:").stdout)
    stopped = await world.service.stop(run.id)
    assert stopped.outcome == STOPPED and "still-going" in stopped.output_tail
    assert run.tmux_name not in _names()
    assert run.session_id not in world.manager._registry.sessions
    assert [r.id for r in await world.service.list(started_by="plugin:handoff")] == [run.id]


@requires_tmux
@pytest.mark.asyncio
async def test_boot_finishes_a_run_whose_tmux_session_is_gone(world):
    _tmux("new-session", "-d", "-s", "carnivore_keepalive")
    run = RunRecord(id="run_000000000001", started_by=OWNER, label=None, command="true", working_dir=world.folder,
                    computer="here", session_id="ses_0000dead", tmux_name="carnivore_run-000000000001",
                    tmux_socket=TEST_SOCKET_NAME, started_at=1.0)
    world.service.store.record(run)
    fresh = RunService(world.manager, world.state, linger_seconds=0).install()
    assert fresh.index.is_hidden_name(run.tmux_name), "hidden from the first moment after a restart"
    assert await fresh.reattach() == 0
    assert fresh.store.get(run.id).outcome == GONE
    assert not fresh.index.is_hidden_name(run.tmux_name)


def _channel_remembered(run_id: str) -> bool:
    try:
        done = subprocess.run(["tmux", "-L", TEST_SOCKET_NAME, "wait-for", script.channel(run_id)],
                              capture_output=True, timeout=1.0, check=False)
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


@requires_tmux
@pytest.mark.asyncio
async def test_draining_a_runs_channel_takes_the_signal_nobody_waits_for(world):
    _tmux("new-session", "-d", "-s", "carnivore_keepalive")
    _tmux("wait-for", "-S", script.channel("run_00000000000a"))
    assert _channel_remembered("run_00000000000a"), "tmux holds the unconsumed signal (the leak)"
    _tmux("wait-for", "-S", script.channel("run_00000000000a"))
    assert await watch.drain_signal(TEST_SOCKET_NAME, "run_00000000000a")
    assert not _channel_remembered("run_00000000000a"), "nothing left after the drain"


@requires_tmux
@pytest.mark.asyncio
async def test_a_stop_drains_the_runs_channel(world, monkeypatch):
    _tmux("new-session", "-d", "-s", "carnivore_keepalive")
    drained: list = []
    real = watch.drain_signal

    async def spy(socket_name: str, run_id: str, **kw):
        drained.append(run_id)
        return await real(socket_name, run_id, **kw)

    monkeypatch.setattr(watch, "drain_signal", spy)
    run = await world.service.start(command="echo up; sleep 30", working_dir=world.folder, started_by=OWNER)
    assert await _until(lambda: "up" in _tmux("capture-pane", "-p", "-t", f"={run.tmux_name}:").stdout)
    await world.service.stop(run.id)
    assert drained == [run.id]
    assert not _channel_remembered(run.id)


@pytest.mark.asyncio
async def test_shutdown_cancels_every_watcher_task(world):
    started = asyncio.Event()

    async def forever() -> None:
        started.set()
        await asyncio.sleep(60)

    task = asyncio.get_running_loop().create_task(forever())
    world.service.tasks["run_000000000002"] = task
    await started.wait()
    await world.service.shutdown()
    assert task.cancelled()


@pytest.mark.asyncio
async def test_the_core_teardown_step_shuts_the_run_service_down_before_closing_hosts():
    from src.core.boot import core

    order: list = []

    class Runs:
        async def shutdown(self) -> None:
            order.append("runs")

    class Hosts:
        async def close_all(self) -> None:
            order.append("hosts")

    ctx = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(run_service=Runs())),
                          session_manager=SimpleNamespace(hosts=Hosts()))
    await core._close_remote_hosts(ctx)
    assert order == ["runs", "hosts"]


def test_an_ended_run_still_on_screen_says_when_its_panel_closes():
    from src.api.run_routes import shape

    registry = SimpleNamespace(get_session=lambda _sid: None)
    service = SimpleNamespace(attachable=lambda _run: True, linger_seconds=60.0, manager=SimpleNamespace(_registry=registry))
    base = dict(id="run_0123456789ab", started_by=OWNER, command="true", working_dir="/", computer="here",
                session_id="ses_0000aaaa", tmux_name="carnivore_run-0123456789ab", tmux_socket="t",
                label=None, started_at=1.0)
    assert shape(service, RunRecord(**base)).closes_at is None, "a live run has no closing time"
    ended = RunRecord(**base, ended_at=100.0, exit_code=0, outcome=EXITED)
    assert shape(service, ended).closes_at == 160.0
    service.attachable = lambda _run: False
    assert shape(service, ended).closes_at is None, "a reaped run has no panel to close"
