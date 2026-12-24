
from __future__ import annotations

from typing import Any, Dict

from src.core.mcp import route_adapters as ra
from src.core.mcp.approvals.cut import cut

_RUN_ID = {"run_id": {"type": "string", "maxLength": 32, "description": "the run id (run_ plus 12 hex), from runs_list or run_create"}}
_START = {
    "command": {"type": "string", "minLength": 1, "maxLength": 16000, "description": "the command, run by the login shell"},
    "working_dir": {"type": "string", "minLength": 1, "maxLength": 4096, "description": "an existing folder on this computer"},
    "label": {"type": "string", "maxLength": 120, "description": "a short name the run log shows"},
}
_LIST = {
    "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
    "started_by": {"type": "string", "maxLength": 80, "description": "only runs started by: owner, or plugin:<id>"},
}


def _start(call: ra.Call) -> Any:
    from src.models import StartRunRequest  # noqa: PLC0415

    body: Dict[str, Any] = {k: call.args[k] for k in ("command", "working_dir", "label") if call.args.get(k) is not None}
    return call.route(call.request, StartRunRequest(**body))


SPECS = (
    ra.RouteTool(
        name="run_create", route="src.api.run_routes:start_run", gate=ra.ACT,
        description="Run one command in a throwaway terminal on this computer: a hidden tmux session that is never in any "
                    "session list or history, reaped a minute after the command ends, and recorded in the run log (exit "
                    "code and a redacted output tail). Answers the run id and the session id a viewer attaches to.",
        properties=_START, required=("command", "working_dir"), invoke=_start,
        summary=lambda args, _target: f"run {cut(args.get('command'), 200, '`')} in {cut(args.get('working_dir'), 120)}",
        example={"command": "make test", "working_dir": "/Users/me/project"},
    ),
    ra.RouteTool(
        name="run_stop", route="src.api.run_routes:stop_run", gate=ra.ACT,
        description="Stop a live run terminal now; its last screen is kept in the run log as stopped.",
        properties=_RUN_ID, required=("run_id",), invoke=lambda call: call.route(call.request, call.args["run_id"]),
        summary=lambda args, _target: f"stop the run {cut(args.get('run_id'), 32)}", example={"run_id": "run_ab12cd34ef56"},
    ),
    ra.RouteTool(
        name="runs_list", route="src.api.run_routes:list_runs", gate=ra.READ, redact=True,
        description="List the run log, newest first: who started each run, the command, folder, computer, start and end, "
                    "exit code and outcome (running, exited, stopped, gone, failed).",
        properties=_LIST,
        invoke=lambda call: call.route(call.request, limit=call.args.get("limit", 50), started_by=call.args.get("started_by")),
    ),
    ra.RouteTool(
        name="run_get", route="src.api.run_routes:get_run", gate=ra.READ, redact=True,
        description="One run from the run log, with its redacted output tail and whether its terminal can be viewed now.",
        properties=_RUN_ID, required=("run_id",), invoke=lambda call: call.route(call.request, call.args["run_id"]),
        example={"run_id": "run_ab12cd34ef56"},
    ),
)

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)
