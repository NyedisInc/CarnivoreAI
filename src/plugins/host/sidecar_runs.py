
from __future__ import annotations

import asyncio
from collections import OrderedDict
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

import structlog

from src.core import resource_push
from src.core.resource_push.topics import RUNS
from src.core.runs import ended
from src.core.runs.service import PLUGIN_PREFIX
from src.core.runs.store import RunRecord
from src.plugins.host.run_capability import RunCapabilityError, Runs
from src.plugins.runtime import guards, sandbox
from src.plugins.runtime.dispatch import PluginContext

logger = structlog.get_logger()

RUN_STATE = "run.state"
COMMAND_MAX = 4000
LABEL_MAX = 120
FOLDER_MAX = 1024
RUN_FIELDS = ("id", "label", "command", "working_dir", "outcome", "exit_code", "started_at", "ended_at", "output_tail", "attachable")
_SEEN_MAX = 512
_LISTENER = "sidecar_runs"
_REFUSALS = {"bad_command": "invalid_params", "folder_missing": "invalid_params", "unknown_run": "not_found", "not_running": "invalid_params",
             "tmux_missing": "unavailable", "not_ready": "unavailable", "start_failed": "unavailable"}


def project(run: Mapping[str, Any]) -> Dict[str, Any]:
    return {name: run.get(name) for name in RUN_FIELDS}


def _text(params: Mapping[str, Any], name: str, limit: int, *, required: bool) -> Optional[str]:
    value = params.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise guards.Refused("invalid_params", f"{name} must be a string of at most {limit} characters")
    return value


class SidecarRuns:

    def __init__(self, app_state: Any, views_of: Callable[[str], Tuple[str, ...]],
                 deliver: Callable[[str, str, int, Any], Any], loop: asyncio.AbstractEventLoop) -> None:
        self._app_state, self._views_of, self._deliver, self._loop = app_state, views_of, deliver, loop
        self._view_runs: Dict[Tuple[str, str], str] = {}
        self._seen: "OrderedDict[str, None]" = OrderedDict()
        self._seq = 0

    def install(self) -> None:
        ended.listen(_LISTENER, self.run_ended)

    def uninstall(self) -> None:
        ended.unlisten(_LISTENER)

    async def call(self, ctx: PluginContext, verb: str, params: Dict[str, Any]) -> Dict[str, Any]:
        runs = Runs(ctx.plugin_id, self._app_state)
        try:
            if verb == "start":
                return await self._start(ctx, runs, params)
            if verb == "show":
                return await self._show(ctx, runs, params)
            run_id = _text(params, "run_id", 40, required=True) or ""
            return {"run": project(await (runs.get(run_id) if verb == "get" else runs.stop(run_id)))}
        except RunCapabilityError as exc:
            raise guards.Refused(_REFUSALS.get(exc.code, "unavailable"), exc.code, {"reason": exc.code}) from exc

    async def _start(self, ctx: PluginContext, runs: Runs, params: Dict[str, Any]) -> Dict[str, Any]:
        command = _text(params, "command", COMMAND_MAX, required=True) or ""
        folder = _text(params, "working_dir", FOLDER_MAX, required=True) or ""
        label = _text(params, "label", LABEL_MAX, required=False)
        view = _text(params, "view", 40, required=False)
        if view is not None and view not in self._views_of(ctx.plugin_id):
            raise guards.Refused("invalid_params", "view must name one of this plugin's declared views", {"reason": "unknown_view"})
        run = await runs.start(command, folder, label)
        if view is not None:
            self._view_runs[(ctx.plugin_id, view)] = str(run["id"])
        logger.info("cplug_run_started", cplug=ctx.plugin_id, run_id=run["id"], view=view)
        return {"run": project(run)}

    async def _show(self, ctx: PluginContext, runs: Runs, params: Dict[str, Any]) -> Dict[str, Any]:
        view = _text(params, "view", 40, required=True) or ""
        if view not in self._views_of(ctx.plugin_id):
            raise guards.Refused("invalid_params", "view must name one of this plugin's declared views", {"reason": "unknown_view"})
        run_id = _text(params, "run_id", 40, required=False)
        run = await runs.get(run_id) if run_id is not None else None
        if run_id is None:
            self._view_runs.pop((ctx.plugin_id, view), None)
        else:
            self._view_runs[(ctx.plugin_id, view)] = run_id
        resource_push.notify(RUNS)
        logger.info("cplug_run_shown", cplug=ctx.plugin_id, run_id=run_id, view=view)
        return {"run": project(run) if run is not None else None}

    def view_run(self, plugin_id: str, view: str) -> Optional[str]:
        return self._view_runs.get((plugin_id, view))

    def forget(self, plugin_id: str) -> None:
        for key in [k for k in self._view_runs if k[0] == plugin_id]:
            del self._view_runs[key]

    def run_ended(self, run: RunRecord) -> None:
        if not run.started_by.startswith(PLUGIN_PREFIX) or run.id in self._seen:
            return
        self._seen[run.id] = None
        while len(self._seen) > _SEEN_MAX:
            self._seen.popitem(last=False)
        plugin_id = run.started_by[len(PLUGIN_PREFIX):]
        view = next((v for (p, v), rid in self._view_runs.items() if p == plugin_id and rid == run.id), None)
        self._seq += 1
        seq, payload = self._seq, {"run_id": run.id, "outcome": run.outcome, "exit_code": run.exit_code, "view": view}
        self._loop.call_soon_threadsafe(lambda: self._loop.create_task(self._push(plugin_id, seq, payload)))

    async def _push(self, plugin_id: str, seq: int, payload: Dict[str, Any]) -> None:
        try:
            sent = await self._deliver(plugin_id, RUN_STATE, seq, payload)
        except (OSError, RuntimeError, asyncio.TimeoutError, sandbox.SandboxUnavailable) as exc:
            logger.warning("cplug_run_state_failed", cplug=plugin_id, run_id=payload["run_id"], error=type(exc).__name__)
            return
        logger.debug("cplug_run_state", cplug=plugin_id, run_id=payload["run_id"], sent=bool(sent))


__all__ = ["RUN_FIELDS", "RUN_STATE", "SidecarRuns", "project"]
