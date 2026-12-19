
from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, List, Mapping

import structlog

from src.core.account_switch.continue_ready import at_empty_prompt
from src.core.attention.fresh_observation import watcher_of
from src.core.notifications.sources.agent_update import stale_sessions
from src.core.notify_caps import effects
from src.core.restart_live_gate import nothing_running
from src.models.activity_status import RESTING

logger = structlog.get_logger(__name__)

PREF_FIELD = "auto_agent_update"

_HANDED_OVER: Dict[str, str] = {}

_running = False

EmptyPromptCheck = Callable[[Any, Any], Awaitable[bool]]


def enabled(read_preferences: Callable[[], Mapping[str, Any]]) -> bool:
    return (read_preferences().get("values") or {}).get(PREF_FIELD) is not False


async def _eligible(manager: Any, session_id: str, installed: str, at_rest_prompt: EmptyPromptCheck) -> bool:
    if _HANDED_OVER.get(session_id) == installed or effects.is_remote(session_id):
        return False
    info = await manager.get_session_info(session_id)
    if info is None or not info.tmux_session or info.activity_status not in RESTING:
        return False
    return await nothing_running(manager, info.tmux_session) and await at_rest_prompt(manager, info)


async def run_pass(app_state: Any, *, at_rest_prompt: EmptyPromptCheck = at_empty_prompt) -> int:
    global _running
    if _running:
        return 0
    _running = True
    try:
        if not enabled(app_state.ui_preferences_store.read):
            return 0
        manager = app_state.session_manager
        installed, stale = stale_sessions(watcher_of(manager))
        _prune({sid for sid, _ in stale})
        if installed is None:
            return 0
        chosen: List[str] = [sid for sid, _ in stale if await _eligible(manager, sid, installed, at_rest_prompt)]
        if not chosen:
            return 0

        async def guard(info: Any) -> bool:
            return bool(info.tmux_session) and await nothing_running(manager, info.tmux_session) and await at_rest_prompt(manager, info)

        status, answer = await effects.restart_agents(app_state, chosen, guard=guard)
        done = [str(sid) for sid in answer.get("restarted_ids", [])] if status == 200 else []
        for sid in done:
            _HANDED_OVER[sid] = installed
        logger.info("auto_agent_update_pass", installed=installed, chosen=len(chosen), restarted=len(done), status=status)
        return len(done)
    except (AttributeError, KeyError, OSError, ValueError, RuntimeError) as exc:
        logger.warning("auto_agent_update_failed", error_type=type(exc).__name__, error=str(exc)[:160])
        return 0
    finally:
        _running = False


def _prune(stale_ids: set) -> None:
    for sid in [sid for sid in _HANDED_OVER if sid not in stale_ids]:
        del _HANDED_OVER[sid]


def forget_for_tests() -> None:
    _HANDED_OVER.clear()
