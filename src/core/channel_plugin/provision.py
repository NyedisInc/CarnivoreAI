
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import structlog

from src.config.mcp_launch import BRIDGE_SCRIPT, CHANNEL_MARKETPLACE, CHANNEL_PLUGIN, SERVER_NAME, channel_plugin_server_doc

log = structlog.get_logger(__name__)

FOLDER_NAME = "channel-plugin"
_DESCRIPTION = "Carnivore channel: pushes Task Manager messages into a running Claude Code session"


class ProvisionError(Exception):
    pass


def marketplace_dir(state_dir: Path) -> Path:
    return Path(state_dir) / FOLDER_NAME


def documents(script: Path = BRIDGE_SCRIPT) -> Dict[str, Dict[str, Any]]:
    return {
        ".claude-plugin/marketplace.json": {
            "name": CHANNEL_MARKETPLACE, "owner": {"name": "Carnivore"},
            "plugins": [{"name": CHANNEL_PLUGIN, "source": f"./plugins/{CHANNEL_PLUGIN}", "description": _DESCRIPTION}],
        },
        f"plugins/{CHANNEL_PLUGIN}/.claude-plugin/plugin.json": {
            "name": CHANNEL_PLUGIN, "version": "1.0.0", "description": _DESCRIPTION, "channels": [{"server": SERVER_NAME}],
        },
        f"plugins/{CHANNEL_PLUGIN}/.mcp.json": {"mcpServers": {SERVER_NAME: channel_plugin_server_doc(script)}},
    }


def _write_if_changed(path: Path, text: str) -> None:
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


def ensure_marketplace(state_dir: Path, script: Path = BRIDGE_SCRIPT) -> Path:
    root = marketplace_dir(state_dir)
    try:
        for rel, doc in documents(script).items():
            _write_if_changed(root / rel, json.dumps(doc, separators=(",", ":")) + "\n")
    except OSError as exc:
        raise ProvisionError(f"{type(exc).__name__}: {exc}") from exc
    return root


def settings_patch(root: Path) -> Dict[str, Any]:
    return {
        "extraKnownMarketplaces": {CHANNEL_MARKETPLACE: {"source": {"source": "directory", "path": str(root)}}},
        "enabledPlugins": {f"{CHANNEL_PLUGIN}@{CHANNEL_MARKETPLACE}": True},
    }
