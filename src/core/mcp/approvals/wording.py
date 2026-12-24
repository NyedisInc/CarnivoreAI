
from __future__ import annotations

import json
from typing import Any, Callable, Dict

from src.core.automations.models import SYSTEM_ACTIONS, target_defaults
from src.core.automations.targets.agent_def import DEFAULT_TOOLS
from src.core.mcp.approvals import diff as approval_diff
from src.core.mcp.approvals.cut import cut, listed

MAX_QUOTED = 80


def quoted(value: Any) -> str:
    return cut(value if value is not None else "", MAX_QUOTED, "'")


def _send_keys(args: Dict[str, Any], target: str, summary: str) -> str:
    parts = [quoted(args["text"])] if args.get("text") else []
    parts += [str(k) for k in args.get("keys") or []]
    waiting = ", which is showing a dialog: this answers it" if "dialog" in args else ""
    return f"type {' + '.join(parts) or 'nothing'} into {target}{waiting}"


def _restart(args: Dict[str, Any], target: str, summary: str) -> str:
    if args.get("pane_live"):
        return f"restart {target}: this stops the running agent and resumes its conversation"
    return f"restart {target} (its agent has exited) and resume its conversation"


def _crosstalk(args: Dict[str, Any], target: str, summary: str) -> str:
    return f"send {target} a first message: {quoted(args.get('text', ''))}"


def _resume(args: Dict[str, Any], target: str, summary: str) -> str:
    return f"resume the paused agent conversation with {target} and send {quoted(args.get('text', ''))}"


def _also(target: Dict[str, Any], *said: str) -> str:
    usual = target_defaults(target.get("kind"))
    rest = [f"{key} {quoted(value if isinstance(value, str) else json.dumps(value, sort_keys=True))}" for key, value in target.items()
            if key not in (*said, "kind", "acknowledge_unattended") and value not in (None, "") and value != usual.get(key)]
    return f"; also set: {', '.join(rest)}" if rest else ""


def target_phrase(target: Any) -> str:
    if not isinstance(target, dict):
        return "runs its target"
    kind = target.get("kind")
    if kind == "agent":
        extra = [tool for tool in target.get("tools") or () if tool not in DEFAULT_TOOLS]
        tools = f", may also use {listed(extra)}" if extra else ""
        added = f", with added instructions {quoted(target['system_prompt_append'])}" if target.get("system_prompt_append") else ""
        key = f", paid with the api key {quoted(target['api_key_connection_id'])}" if target.get("api_key_connection_id") else ""
        own = ", with this computer's settings, hooks and MCP servers" if target.get("settings") == "normal" and target.get("permission") != "edits_in_folder" else ""
        level = {"edits_in_folder": "can edit files in its folder", "unattended": "UNATTENDED with no permission prompts"}.get(
            target.get("permission"), "read only")
        return (f"runs a claude agent in {quoted(target.get('folder', ''))} as login {cut(target.get('login_account_id') or 'the default')}, "
                f"model {cut(target.get('model') or 'default')}{key}, {level}{tools}{own}, up to ${target.get('max_budget_usd', 1.0)} and {target.get('max_turns', 30)} turns, "
                f"told {quoted(target.get('prompt', ''))}{added}"
                + _also(target, "folder", "login_account_id", "model", "api_key_connection_id", "permission", "tools", "settings",
                        "max_budget_usd", "max_turns", "prompt", "system_prompt_append"))
    if kind == "recipe":
        name = target.get("recipe")
        given = f" with {quoted(json.dumps(target['params'], sort_keys=True))}" if target.get("params") else ""
        return (f"runs the system action {name}" if name in SYSTEM_ACTIONS else f"runs the {name} report") + given
    if kind == "command":
        return f"runs the allowed command {quoted(target.get('command', ''))}{_also(target, 'command')}"
    if kind == "sequence":
        return "runs in order: " + "; then ".join(target_phrase(step) for step in target.get("steps") or ())
    if kind == "session_message":
        named = f" (called {quoted(target['session_name'])} by whoever set this up, not checked)" if target.get("session_name") else ""
        gone = f", or starts a new session in project {target.get('project_id')} if it is gone" if target.get("if_gone") != "fail" else ""
        return (f"sends session {quoted(target.get('session_uuid', ''))}{named} the message {quoted(target.get('text', ''))}{gone}"
                + _also(target, "session_uuid", "session_name", "text", "if_gone", "project_id"))
    if kind == "blueprint_launch":
        return f"launches blueprint {quoted(target.get('blueprint_uuid', ''))}{_also(target, 'blueprint_uuid')}"
    if kind == "swarm_card":
        return f"deals a swarm card {quoted(target.get('title', ''))}{_also(target, 'title')}"
    return "runs its target"


def _with_diff(sentence: str, args: Dict[str, Any]) -> str:
    listed = approval_diff.markdown(args.get("diff"))
    return f"{sentence}\n\n{listed}" if listed else sentence


def _automation_create(args: Dict[str, Any], target: str, summary: str) -> str:
    return _with_diff(f"create automation {quoted(args.get('name', ''))}: cron {quoted(args.get('cron', ''))}, "
                      f"{target_phrase(args.get('target'))}", args)


def _automation_update(args: Dict[str, Any], target: str, summary: str) -> str:
    fields = sorted(k for k in args if k not in ("automation_id", "revision", "automation", "diff"))
    who = quoted(args["automation"]) if args.get("automation") else args.get("automation_id", "")
    sentence = f"edit automation {who}: change {', '.join(fields)}"
    if isinstance(args.get("target"), dict):
        sentence = f"{sentence}; it then {target_phrase(args['target'])}"
    return _with_diff(sentence, args)


def _automation_delete(args: Dict[str, Any], target: str, summary: str) -> str:
    who = quoted(args["automation"]) if args.get("automation") else args.get("automation_id", "")
    return _with_diff(f"delete automation {who} and its run history", args)


_TARGETLESS = frozenset({"automation_create", "automation_update", "automation_delete"})

_RULES: Dict[str, Callable[[Dict[str, Any], str, str], str]] = {
    "session_send_keys": _send_keys,
    "session_restart": _restart,
    "session_stop": lambda args, target, summary: f"stop {target} (it sleeps; its row and conversation stay)",
    "session_delete": lambda args, target, summary: f"DELETE {target}: its tmux session is killed",
    "crosstalk_send": _crosstalk,
    "crosstalk_resume": _resume,
    "automation_create": _automation_create,
    "automation_update": _automation_update,
    "automation_delete": _automation_delete,
}


def plain(action: str, args: Dict[str, Any], target_name: str, summary: str) -> str:
    rule = _RULES.get(action)
    if rule is None or (not target_name and action not in _TARGETLESS):
        return summary or action.replace("_", " ")
    try:
        return rule(args, target_name, summary)
    except (KeyError, TypeError, AttributeError):
        return summary or action.replace("_", " ")
