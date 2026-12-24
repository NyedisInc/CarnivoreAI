
from __future__ import annotations

from typing import Any

from src.core.mcp import federated, key_gate, restart_account_args, route_adapters as ra, session_target
from src.core.mcp.caller import AgentCaller
from src.core.mcp.common import _TARGET_SCHEMA, ToolError, _ok


def _rename(call: ra.Call) -> Any:
    from src.models.session_requests import RenameSessionRequest

    t = call.target
    ident = call.session_id if t is None or t.live else t.session_uuid
    return call.route(call.request, ident, RenameSessionRequest(new_name=call.args["name"]))


def _theme(call: ra.Call) -> Any:
    from src.models.themes import UpdateThemeRequest

    return call.route(call.request, call.tmux_name, UpdateThemeRequest(theme_id=call.args.get("theme_id") or None))


def _unread(call: ra.Call) -> Any:
    from src.models.session_requests import SetUnreadRequest

    return call.route(call.request, call.tmux_name, SetUnreadRequest(unread=call.args["unread"]))


def _mute(call: ra.Call) -> Any:
    from src.models.notifications import MuteNotificationsRequest

    return call.route(call.request, call.session_uuid, MuteNotificationsRequest(muted=call.args["muted"]))


def _wake(call: ra.Call) -> Any:
    from src.api.session_sleep_routes import WakeRequest

    if call.target is not None and call.target.live:
        raise ToolError("that session is already live; nothing to wake")
    agent_type = call.args.get("agent_type")
    if call.target is not None and call.target.kind == session_target.KIND_CLOSED:
        return _reopen_closed(call, agent_type, *restart_account_args.read(call.args))
    account, pin = restart_account_args.read(call.args)
    start_fresh = call.args.get("start_fresh") is True
    if not (agent_type or account or start_fresh):
        return call.route(call.request, call.session_uuid, None)
    return call.route(call.request, call.session_uuid,
                      WakeRequest(agent_type=agent_type, account_id=account, account_pinned=pin, start_fresh=start_fresh))


def _reopen_closed(call: ra.Call, agent_type: Any, account: Any = None, pin: bool = False) -> Any:
    import importlib

    from src.core.session_recreate import has_tmux_identity

    row = (call.target.row if call.target is not None else None) or {}
    if row and not has_tmux_identity(row):
        if account or pin:
            raise ToolError("an imported session reopens on the project's default account: leave account out")
        if agent_type:
            raise ToolError("an imported session reopens on the project's default agent: leave agent_type out")
        apply_routes = importlib.import_module("src.api.session_restart_apply_routes")
        return apply_routes.restart_session(call.request, call.session_uuid)
    recreate_routes = importlib.import_module("src.api.recreate_routes")
    chosen = agent_type or (call.target.row or {}).get("agent_type")
    if not chosen:
        raise ToolError("that closed session has no recorded agent_type: pass agent_type (a wrapper id)")
    return recreate_routes.recreate_session(
        call.request, recreate_routes.RecreateRequest(
            session_uuid=call.session_uuid, agent_type=chosen, account_id=account, account_pinned=pin))


def _wake_summary(args: dict, target: Any) -> str:
    on = restart_account_args.shown(args.get("account"), bool(args.get("always_use_account")))
    if target is not None and target.kind == session_target.KIND_CLOSED:
        return f"reopen the closed session {target.shown} (resumes its conversation{on})"
    what = "starts a new conversation" if args.get("start_fresh") is True else "resumes its conversation"
    return f"wake the asleep session {target.shown if target else args.get('target')} ({what}{on})"


async def _wake_precheck(args: dict, target: Any) -> None:
    account, pin = restart_account_args.read(args)
    if target is not None and not target.live:
        agent = args.get("agent_type") or (target.row or {}).get("agent_type")
        await restart_account_args.refuse_bad(account, pin, agent)


def _mcp_reconnect(call: ra.Call) -> Any:
    from src.api.mcp_reconnect_routes import McpReconnectRequest

    return call.route(call.request, call.session_id, McpReconnectRequest(server=call.args.get("server")))


def _mcp_reconnect_summary(args: dict, target: Any) -> str:
    which = args.get("server") or "every dropped server"
    return f"type /mcp reconnect into {target.shown if target else args.get('target')} ({which}); refused if it is busy"


def _stop_leftovers(call: ra.Call) -> Any:
    return call.route(call.request, call.session_id, None)


def _stop_leftovers_summary(args: dict, target: Any) -> str:
    return (f"stop the shells left behind by finished subagents in {target.shown if target else args.get('target')} "
            "(only pids measured as leftovers of this session)")


SPECS = (
    ra.RouteTool(
        name="session_rename", route="src.api.session_rename_routes:rename_session_endpoint", gate=ra.ARRANGE,
        description="Set a session's label, live or asleep (what the drawer shows; the tmux name never moves). Up to 200 characters.",
        properties={"name": {"type": "string", "maxLength": 200}}, required=("name",),
        reach=session_target.STORED, local_only=False, invoke=_rename, example={"name": "build bot"},
    ),
    ra.RouteTool(
        name="session_theme_set", route="src.api.session_theme_routes:set_session_theme", gate=ra.ARRANGE,
        description="Pin a theme on one session (theme_id from themes_list), or clear it (theme_id null) so it follows "
                    "its project's and then the global theme.",
        properties={"theme_id": {"type": ["string", "null"]}}, required=("theme_id",),
        reach=session_target.STORED, invoke=_theme, example={"theme_id": "matrix"},
    ),
    ra.RouteTool(
        name="session_unread_set", route="src.api.session_theme_routes:set_session_unread", gate=ra.ARRANGE,
        description="Mark one session unread for follow-up (unread true), or read (false), on every device.",
        properties={"unread": {"type": "boolean"}}, required=("unread",),
        reach=session_target.STORED, invoke=_unread, example={"unread": True},
    ),
    ra.RouteTool(
        name="session_notifications_set", route="src.api.session_records_routes:set_session_notification_policy",
        gate=ra.ARRANGE,
        description="Mute (muted true) or unmute one session's notifications, live or asleep. A state, not a toggle.",
        properties={"muted": {"type": "boolean"}}, required=("muted",),
        reach=session_target.STORED, needs_uuid=True, invoke=_mute, example={"muted": True},
    ),
    ra.RouteTool(
        name="session_mcp_reconnect", route="src.api.mcp_reconnect_routes:reconnect_mcp", gate=ra.ACT,
        description="Reconnect the MCP servers a live claude lost (listing mcp_health.dropped): types /mcp reconnect. "
                    "Idle sessions only; busy is refused. Waits for the owner's approval unless Beast Mode is armed.",
        properties={"server": {"type": "string", "maxLength": 200}}, reach=session_target.LIVE,
        invoke=_mcp_reconnect, summary=_mcp_reconnect_summary, example={},
    ),
    ra.RouteTool(
        name="session_leftover_shells_stop", route="src.api.session_background_work_routes:stop_leftover_shells", gate=ra.ACT,
        description="Stop the background shells a live Claude session's FINISHED subagents left behind (see leftovers and "
                    "owner_finished in session_background_jobs_list). Signals only pids it measures as leftovers of that "
                    "session, each re-checked at kill time; never a pattern. Waits for the owner's approval unless Beast Mode is armed.",
        properties={}, reach=session_target.LIVE, invoke=_stop_leftovers, summary=_stop_leftovers_summary, example={},
    ),
    ra.RouteTool(
        name="session_wake", route="src.api.session_sleep_routes:wake_session", gate=ra.ACT,
        description="Wake an asleep session (target its session_uuid or tmux name from sessions_list include_asleep) onto the same "
                    "conversation; a CLOSED one (include_closed) with a known conversation reopens by session_uuid. "
                    "agent_type, start_fresh, account and always_use_account work as their fields say. "
                    "Waits for the owner's approval unless Beast Mode is armed or a Swarm agent wakes a session of this computer.",
        properties={"agent_type": {"type": "string", "description": "picks a launch wrapper"},
                    "start_fresh": {"type": "boolean", "description": "Start a new conversation on the same row when the stored "
                                    "conversation never wrote a transcript; otherwise the wake resumes as normal (default false)."},
                    **restart_account_args.PROPERTIES},
        reach=session_target.CLOSED, needs_uuid=True,
        invoke=_wake, summary=_wake_summary, precheck=_wake_precheck, example={},
    ),
)

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)


async def session_interrupt(manager: Any, caller: AgentCaller, args: dict) -> dict:
    from src.api import session_interrupt_routes
    from src.core.mcp.write_tools import _gated, _via_route
    from src.models.background_work import InterruptRequest

    if set(args) - {"target"}:
        raise ToolError("session_interrupt takes only target")
    info = await session_target.live_info(manager, args, "session_interrupt")
    request = ra.route_request(manager)
    seen = await key_gate.look(request.app, info)

    async def run(_approved: bool) -> dict:
        if federated.is_remote(info):
            fresh = await federated.resolved_again(info.session.id, info.session.tmux_created_epoch)
            await key_gate.require(request.app, fresh, seen)
            return _ok(await federated.forward(fresh, "POST", "/sessions/{session_id}/interrupt", {"confirm": True}))
        await key_gate.require(request.app, info, seen)
        answer = await _via_route(session_interrupt_routes.interrupt_session(request, info.session.id,
                                                                             InterruptRequest(confirm=True)))
        return _ok(answer.model_dump())

    return await _gated(manager, caller, info, "session_interrupt", "press Escape once (interrupt the agent)", {}, run, dialog=seen, hold_held_peer=True)


WRITE_TOOLS["session_interrupt"] = (
    "Interrupt a live agent session: press Escape once. Aimed at another session, or any session on a paired "
    "computer, it waits for the owner's approval unless Beast Mode is armed.",
    {"target": _TARGET_SCHEMA}, ["target"], session_interrupt,
)


ROTATE_SELF_NOTE = "Rotating your own session returns at once; the rest runs after your turn ends and your new conversation opens with a pointer prompt."


async def session_rotate(manager: Any, caller: AgentCaller, args: dict) -> dict:
    from src.api import session_rotate_routes
    from src.core.mcp.write_tools import _gated, _via_route

    if set(args) - {"target", "handoff_path"}:
        raise ToolError("session_rotate takes only target and handoff_path")
    handoff = args.get("handoff_path")
    if handoff is not None and not isinstance(handoff, str):
        raise ToolError("handoff_path must be a string")
    info = await session_target.live_info(manager, args, "session_rotate")
    if federated.is_remote(info):
        raise ToolError("session_rotate is local only: call it on the computer that owns the session")
    request = ra.route_request(manager)
    own = info.tmux_session == caller.tmux_name or info.session.id in (caller.session_id, caller.current_session_id)

    async def run(_approved: bool) -> dict:
        body = session_rotate_routes.RotateBody(handoff_path=handoff, wait=not own)
        job = await _via_route(session_rotate_routes.start_rotation(request.app.state, info.session.id, body, self_rotation=own))
        answer = session_rotate_routes.view_of(job).model_dump()
        return _ok({**answer, "note": ROTATE_SELF_NOTE} if own else answer)

    summary = "rotate this session into a fresh conversation (handoff, /clear, pointer prompt); refused unless it is idle"
    return await _gated(manager, caller, info, "session_rotate", summary, {"handoff_path": handoff}, run)


WRITE_TOOLS["session_rotate"] = (
    "Rotate an idle Claude session into a fresh conversation: writes (or uses the named) handoff file, clears the session, "
    "points it at the handoff. Pass handoff_path for your own session. Another session's rotation waits for the owner "
    "unless Beast Mode is armed.",
    {"target": _TARGET_SCHEMA, "handoff_path": {"type": "string", "maxLength": 1000,
                                                "description": "A handoff file inside the session's folder; omit to have the session asked to write one."}},
    ["target"], session_rotate,
)
