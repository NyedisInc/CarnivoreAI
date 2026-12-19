
from __future__ import annotations

from typing import Dict

from src.config import mcp_launch
from src.core.owner_identity.spawn_env import identity_env


def pane_env_extras(port: int) -> Dict[str, str]:
    return {**mcp_launch.spawn_env(port), **identity_env()}
