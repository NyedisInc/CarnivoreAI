
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Optional

import structlog

from src.core import resource_push
from src.core.cross_session_search import strip_ansi
from src.core.resource_push.topics import RUNS
from src.core.runs import ended, script
from src.core.runs.store import EXITED, GONE, STOPPED, RunRecord, RunStoreError
from src.core.stream_redactor import redact_whole
from src.core.tmux_discovery import tmux_argv_prefix

if TYPE_CHECKING:
    from src.core.runs.service import RunService

logger = structlog.get_logger()

TAIL_LINES = 200
TAIL_MAX_CHARS = 16_000
DRAIN_SECONDS = 0.3
_ABSENT_MARKERS = (b"can't find session", b"no server running", b"error connecting", b"session not found")


def clean_tail(raw: bytes) -> str:
    text = redact_whole(strip_ansi(raw.decode("utf-8", errors="replace")).replace("\r\n", "\n").replace("\r", "\n"))
    lines = text.rstrip("\n").split("\n")
    return "\n".join(lines[-TAIL_LINES:])[-TAIL_MAX_CHARS:]


async def has_session(socket_name: str, name: str) -> Optional[bool]:
    proc = await asyncio.create_subprocess_exec(*tmux_argv_prefix(socket_name), "has-session", "-t", f"={name}",
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    _out, err = await proc.communicate()
    if proc.returncode == 0:
        return True
    return False if any(m in (err or b"").lower() for m in _ABSENT_MARKERS) else None


async def wait_for_signal(socket_name: str, run_id: str) -> int:
    proc = await asyncio.create_subprocess_exec(*tmux_argv_prefix(socket_name), "wait-for", script.channel(run_id),
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        return await proc.wait()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def drain_signal(socket_name: str, run_id: str, *, timeout: float = DRAIN_SECONDS) -> bool:
    try:
        return await asyncio.wait_for(wait_for_signal(socket_name, run_id), timeout) == 0
    except asyncio.TimeoutError:
        return False


async def capture_tail(service: "RunService", run: RunRecord) -> str:
    backend = service.manager._registry.get_backend(run.session_id) if run.session_id else None
    if backend is None:
        return ""
    try:
        raw = await asyncio.to_thread(backend.capture_scrollback, TAIL_LINES)
    except (OSError, RuntimeError) as exc:
        logger.warning("run_tail_capture_failed", run_id=run.id, error=type(exc).__name__)
        return ""
    return clean_tail(raw or b"")


async def finish(service: "RunService", run: RunRecord, *, stopped: bool = False, tail: Optional[str] = None) -> Optional[RunRecord]:
    code = await asyncio.to_thread(script.read_exit_code, service.state_dir, run.id)
    if tail is None or tail == "":
        tail = await capture_tail(service, run) or (tail or "")
    outcome = STOPPED if stopped else EXITED if code is not None else GONE
    try:
        done = await asyncio.to_thread(service.store.finish, run.id, outcome=outcome, exit_code=code, output_tail=tail)
    except RunStoreError as exc:
        logger.error("run_finish_not_recorded", run_id=run.id, error=str(exc))
        return None
    logger.info("run_finished", run_id=run.id, outcome=done.outcome if done else outcome, exit_code=code)
    resource_push.notify(RUNS)
    if done is not None:
        ended.emit(done)
    return done


async def reap(service: "RunService", run: RunRecord) -> None:
    from src.core.session_sleep import close_for_sleep  # noqa: PLC0415

    try:
        if run.tmux_name and run.tmux_socket:
            await close_for_sleep(service.manager, name=run.tmux_name, socket=run.tmux_socket)
    except RuntimeError as exc:
        logger.warning("run_reap_close_failed", run_id=run.id, error=str(exc))
    finally:
        service.index.unlink(run.id)
        if run.session_id:
            service.index.release(run.session_id)
    try:
        await asyncio.to_thread(script.remove_run_files, service.state_dir, run.id)
    except script.RunScriptError as exc:
        logger.warning("run_files_not_removed", run_id=run.id, error=str(exc))
    logger.info("run_reaped", run_id=run.id)
    resource_push.notify(RUNS)


async def watch(service: "RunService", run: RunRecord) -> None:
    rc = await wait_for_signal(run.tmux_socket or service.manager.tmux_socket_name(), run.id)
    if rc != 0:
        logger.warning("run_wait_ended_without_signal", run_id=run.id, rc=rc)
    await finish(service, run)
    await asyncio.sleep(service.linger_seconds)
    await reap(service, run)


def spawn(service: "RunService", run: RunRecord) -> "asyncio.Task[Any]":
    task = asyncio.get_running_loop().create_task(watch(service, run), name=f"run-watch-{run.id}")
    service.tasks[run.id] = task
    task.add_done_callback(lambda done: _watch_ended(service, run.id, done))
    return task


def _watch_ended(service: "RunService", run_id: str, task: "asyncio.Task[Any]") -> None:
    if service.tasks.get(run_id) is task:
        service.tasks.pop(run_id, None)
    if not task.cancelled() and task.exception() is not None:
        logger.error("run_watch_failed", run_id=run_id, error=type(task.exception()).__name__)
