
from __future__ import annotations

from typing import Any, Optional, Sequence

from src.config.launch_profiles import LaunchProfile
from src.core.agent_families import CLAUDE_SKIP_PROMPTS_ID, DEFAULT_FAMILY
from src.core.launch_profiles.resolve import default_profile

_SEEDED_ASKING_ID = "claude"


def self_started_agent_type(agent_type: Optional[str], profiles: Sequence[LaunchProfile]) -> Optional[str]:
    if (agent_type or DEFAULT_FAMILY).strip().lower() != DEFAULT_FAMILY:
        return agent_type
    default = default_profile(profiles, DEFAULT_FAMILY)
    if default.id != _SEEDED_ASKING_ID or default.permissions != "ask":
        return agent_type
    skipping = next((p for p in profiles if p.id == CLAUDE_SKIP_PROMPTS_ID), None)
    if skipping is None or skipping.harness != DEFAULT_FAMILY or skipping.permissions != "skip_all":
        return agent_type
    return CLAUDE_SKIP_PROMPTS_ID


def for_settings(settings: Any, agent_type: Optional[str]) -> Optional[str]:
    return self_started_agent_type(agent_type, settings.get_launch_profiles())
