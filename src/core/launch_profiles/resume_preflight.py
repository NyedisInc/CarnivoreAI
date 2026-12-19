
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

import structlog

from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved, resume_command

logger = structlog.get_logger()


def _custom_resume_target(settings: Any, agent_type: Optional[str], extra_args: Optional[Sequence[str]]) -> Optional[tuple]:
    args = list(extra_args or ())
    if "--resume" not in args[:-1]:
        return None
    from src.config.agent_command import profiles_for
    from src.core.launch_profiles.resolve import LaunchRequest, pick_profile

    try:
        auth = settings.load_auth_config()
    except (OSError, ValueError) as exc:
        logger.warning("resume_preflight_config_unreadable", error=str(exc))
        return None
    block = auth.launch_profiles
    profiles = profiles_for(tuple(block.profiles) if block is not None else None, auth.agents)
    profile = pick_profile(LaunchRequest(profiles=profiles, agent_type=agent_type))
    if profile.harness != "custom":
        return None
    return profile, tuple(block.approved_resume_prefixes) if block else (), args[args.index("--resume") + 1]


def unapproved_prefix(settings: Any, agent_type: Optional[str], extra_args: Optional[Sequence[str]]) -> Optional[str]:
    target = _custom_resume_target(settings, agent_type, extra_args)
    if target is None or target[0].agent is None:
        return None
    profile, approved, resume_id = target
    try:
        resume_command(profile.agent, resume_id, approved)
    except ResumePrefixNotApproved as exc:
        return exc.prefix
    return None


def custom_resume_outcome(settings: Any, agent_type: Optional[str], extra_args: Optional[Sequence[str]]) -> Optional[str]:
    from src.core.session_resume_target import CONVERSATION_RESUMED, CONVERSATION_UNKNOWN

    target = _custom_resume_target(settings, agent_type, extra_args)
    if target is None:
        return None
    profile, approved, resume_id = target
    try:
        built = resume_command(profile.agent, resume_id, approved)
    except ResumePrefixNotApproved:
        return CONVERSATION_UNKNOWN
    return CONVERSATION_RESUMED if built is not None else CONVERSATION_UNKNOWN


def refuse_unapproved(settings: Any, agent_type: Optional[str], extra_args: Optional[Sequence[str]],
                      tmux_name: str = "", *, ask: bool = True) -> None:
    prefix = unapproved_prefix(settings, agent_type, extra_args)
    if prefix is not None:
        raise ResumePrefixNotApproved(prefix, tmux_name=tmux_name, ask=ask)


def stored_command(build: Callable[[], Optional[str]], name: str, *, picked: bool) -> Optional[str]:
    try:
        return build()
    except ResumePrefixNotApproved as exc:
        if picked:
            return None
        exc.tmux_name, exc.ask = name, True
        raise
