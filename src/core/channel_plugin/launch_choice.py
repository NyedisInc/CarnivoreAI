
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import structlog

from src.config import claude_settings_arg
from src.config.mcp_launch import BRIDGE_SCRIPT
from src.core.channel_plugin import approval, provision

log = structlog.get_logger(__name__)


def plugin_args(args: List[str], state_dir: Path, *, managed_path: Optional[Path] = None,
                bridge_script: Optional[Path] = BRIDGE_SCRIPT) -> Optional[List[str]]:
    if bridge_script is None or not bridge_script.is_file():
        return None
    if not approval.plugin_approved(managed_path):
        return None
    try:
        root = provision.ensure_marketplace(state_dir, bridge_script)
    except provision.ProvisionError as exc:
        log.warning("channel_plugin_folder_unwritable", error=str(exc))
        return None
    patch: Dict[str, Any] = provision.settings_patch(root)
    merged = claude_settings_arg.merge(args, patch)
    if merged is None:
        log.warning("channel_plugin_settings_unmergeable")
    return merged
