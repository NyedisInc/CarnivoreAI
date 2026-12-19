
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import structlog

from src.config.mcp_launch import CHANNEL_MARKETPLACE, CHANNEL_PLUGIN

log = structlog.get_logger(__name__)

MANAGED_SETTINGS_PATH = Path("/Library/Application Support/ClaudeCode/managed-settings.json")


def _lists(entry: Any) -> bool:
    return (isinstance(entry, dict) and entry.get("marketplace") == CHANNEL_MARKETPLACE and entry.get("plugin") == CHANNEL_PLUGIN)


def plugin_approved(path: Optional[Path] = None) -> bool:
    path = MANAGED_SETTINGS_PATH if path is None else path
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as exc:
        log.warning("channel_plugin_managed_settings_unreadable", error_type=type(exc).__name__)
        return False
    if not isinstance(doc, dict) or doc.get("channelsEnabled") is not True:
        return False
    allowed = doc.get("allowedChannelPlugins")
    return isinstance(allowed, list) and any(_lists(e) for e in allowed)
