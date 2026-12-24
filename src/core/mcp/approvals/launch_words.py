
from __future__ import annotations

import os
from typing import Optional

from src.core.launch_profiles.summary import PERMISSION_BADGES
from src.core.mcp.approvals.cut import cut


def launch_words(agent_type: Optional[str], working_dir: str) -> str:
    from src.plugins.host import session_create_launch as launch  # noqa: PLC0415

    try:
        found = launch.resolve({"name": os.path.basename(working_dir), "path": working_dir}, agent_type)
    except (launch.LaunchUnresolvable, OSError, ValueError):
        return f" as {cut(agent_type or 'the default agent')} (its permissions could not be read)"
    posture = (PERMISSION_BADGES["skip_all"] if found.skips_permissions
               else "a custom command, its permissions cannot be checked" if found.unchecked else found.badge)
    return f" as {cut(found.profile_label)} ({posture})"
