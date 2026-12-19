
from __future__ import annotations

import asyncio
import os
import secrets
import shlex
import socket as socket_module
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import structlog

from src.config import settings
from src.core import resource_push
from src.core.product_identity import TMUX_SESSION_PREFIX
from src.core.resource_push.topics import RUNS
from src.core.runs import script, watch
from src.core.runs.index import RUN_KIND, RunIndex
from src.core.runs.store import FAILED, RUNNING, RunRecord, RunStore, RunStoreError
from src.core.tmux_discovery import resolve_tmux_path
from src.models.sessions import Session, SessionStatus

logger = structlog.get_logger()

LINGER_SECONDS = 60.0
OWNER = "owner"
PLUGIN_PREFIX = "plugin:"


class RunRefused(Exception):

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def this_computer() -> str:
    return socket_module.gethostname().split(".")[0] or "this computer"


class RunService:

    def __init__(self, manager: Any, state_dir: Path, *, linger_seconds: float = LINGER_SECONDS) -> None:
        self.manager = manager
        self.state_dir = Path(state_dir)
        self.linger_seconds = linger_seconds
        self.store = RunStore(self.state_dir)
        self.index = RunIndex()
        self.tasks: Dict[str, "asyncio.Task[Any]"] = {}

    def install(self) -> "RunService":
        try:
            for run in self.store.running():
                if run.tmux_name:
                    self.index.link(run.id, run.tmux_name)
        except RunStoreError as exc:
            logger.warning("run_index_load_failed", error=str(exc))
        self.manager._registry.hide_kind(RUN_KIND, self.index.is_hidden_session)
        return self


    async def start(self, *, command: str, working_dir: str, started_by: str, label: Optional[str] = None) -> RunRecord:
        folder = os.path.realpath(os.path.expanduser(working_dir or ""))
        if not working_dir or not os.path.isdir(folder):
            raise RunRefused(409, "folder_missing", "that folder is not there")
        tmux_path = resolve_tmux_path()
        if tmux_path is None:
            raise RunRefused(503, "tmux_missing", "tmux is not installed on this computer")
        run_id, session_id = f"run_{secrets.token_hex(6)}", self._fresh_session_id()
        socket_name = self.manager.tmux_socket_name()
        run = RunRecord(id=run_id, started_by=started_by, label=(label or "").strip()[:120] or None, command=command,
                        working_dir=folder, computer=this_computer(), session_id=session_id,
                        tmux_name=f"{TMUX_SESSION_PREFIX}run-{run_id[4:]}", tmux_socket=socket_name,
                        started_at=time.time())
        self.index.reserve(session_id)
        try:
            wrapper = await asyncio.to_thread(script.write_run_files, self.state_dir, run_id, command,
                                              tmux_path=tmux_path, socket_name=socket_name)
        except script.RunScriptError as exc:
            self.index.release(session_id)
            raise RunRefused(400, "bad_command", str(exc)) from exc
        try:
            await asyncio.to_thread(self.store.record, run)
        except RunStoreError as exc:
            self.index.release(session_id)
            await asyncio.to_thread(script.remove_run_files, self.state_dir, run_id)
            raise RunRefused(500, "start_failed", str(exc)) from exc
        try:
            await self._spawn(run, wrapper)
        except Exception as exc:  # noqa: BLE001
            await self._fail(run, exc)
            raise RunRefused(500, "start_failed", f"the run could not start: {type(exc).__name__}") from exc
        logger.info("run_started", run_id=run_id, started_by=started_by, tmux_name=run.tmux_name)
        resource_push.notify(RUNS)
        watch.spawn(self, run)
        return run

    def _fresh_session_id(self) -> str:
        while True:
            sid = f"ses_{uuid.uuid4().hex[:8]}"
            if sid not in self.manager._registry.sessions:
                return sid

    async def _spawn(self, run: RunRecord, wrapper: Path) -> None:
        from src.core.session_backend import build_backend  # noqa: PLC0415

        sid = str(run.session_id)
        backend = build_backend(settings, session_id=sid, working_dir=Path(run.working_dir),
                                on_output=self.manager._make_output_handler(sid),
                                viewer_probe=self.manager._make_viewer_probe(sid),
                                session_name=run.tmux_name, socket_name_override=run.tmux_socket)
        await backend.start(command=f"/bin/sh {shlex.quote(str(wrapper))}")
        self.index.link(run.id, str(run.tmux_name))
        self.manager._registry.register(self._session(run, getattr(backend, "pid", None)), backend)
        self.index.release(sid)

    @staticmethod
    def _session(run: RunRecord, pid: Optional[int]) -> Session:
        return Session(id=str(run.session_id), pty_pid=pid, working_dir=run.working_dir, status=SessionStatus.RUNNING,
                       agent_type="shell", tmux_session=run.tmux_name)

    async def _fail(self, run: RunRecord, exc: BaseException) -> None:
        logger.error("run_start_failed", run_id=run.id, error=type(exc).__name__)
        try:
            await asyncio.to_thread(self.store.finish, run.id, outcome=FAILED, exit_code=None,
                                    output_tail=f"the run could not start: {type(exc).__name__}")
        except RunStoreError as store_exc:
            logger.error("run_failure_not_recorded", run_id=run.id, error=str(store_exc))
        await watch.reap(self, run)


    async def stop(self, run_id: str) -> RunRecord:
        run = await self.get(run_id)
        if run.outcome != RUNNING:
            raise RunRefused(409, "not_running", "that run has already ended")
        tail = await watch.capture_tail(self, run)
        task = self.tasks.get(run_id)
        if task is not None:
            task.cancel()
        await watch.reap(self, run)
        done = await watch.finish(self, run, stopped=True, tail=tail)
        await watch.drain_signal(run.tmux_socket or self.manager.tmux_socket_name(), run.id)
        return done or await self.get(run_id)

    async def get(self, run_id: str) -> RunRecord:
        try:
            run = await asyncio.to_thread(self.store.get, run_id)
        except RunStoreError as exc:
            raise RunRefused(503, "log_unreadable", str(exc)) from exc
        if run is None:
            raise RunRefused(404, "unknown_run", "no such run")
        return run

    async def list(self, *, limit: int = 100, started_by: Optional[str] = None) -> List[RunRecord]:
        try:
            return await asyncio.to_thread(self.store.list, limit=limit, started_by=started_by)
        except RunStoreError as exc:
            raise RunRefused(503, "log_unreadable", str(exc)) from exc

    def attachable(self, run: RunRecord) -> bool:
        return bool(run.session_id) and self.manager._registry.get_backend(str(run.session_id)) is not None


    async def reattach(self) -> int:
        try:
            live = await asyncio.to_thread(self.store.running)
        except RunStoreError as exc:
            logger.warning("run_reattach_log_unreadable", error=str(exc))
            return 0
        attached = 0
        for run in live:
            try:
                attached += await self._reattach_one(run)
            except Exception as exc:  # noqa: BLE001
                logger.warning("run_reattach_failed", run_id=run.id, error=type(exc).__name__)
        return attached

    async def _reattach_one(self, run: RunRecord) -> int:
        from src.core.session_backend import build_backend  # noqa: PLC0415

        present = await watch.has_session(str(run.tmux_socket), str(run.tmux_name)) if run.tmux_name else False
        if present is None:
            return 0
        if not present:
            await watch.finish(self, run)
            await watch.reap(self, run)
            return 0
        sid = str(run.session_id)
        self.index.link(run.id, str(run.tmux_name))
        backend = build_backend(settings, session_id=sid, working_dir=Path(run.working_dir),
                                on_output=self.manager._make_output_handler(sid),
                                viewer_probe=self.manager._make_viewer_probe(sid),
                                session_name=run.tmux_name, socket_name_override=run.tmux_socket)
        try:
            await backend.attach_existing(needs_pipe_setup=True)
        except Exception as exc:  # noqa: BLE001
            logger.info("run_reattach_pane_dead", run_id=run.id, error=type(exc).__name__)
            await watch.finish(self, run)
            await watch.reap(self, run)
            return 0
        self.manager._registry.register(self._session(run, getattr(backend, "pid", None)), backend)
        watch.spawn(self, run)
        return 1

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
