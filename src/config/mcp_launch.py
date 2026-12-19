
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

URL_ENV = "CARNIVORE_MCP_URL"
SERVER_NAME = "carnivore"
CODEX_TOOL_TIMEOUT_SEC = 120

CLAUDE_MCP_CONFIG_FLAG = "--mcp-config"

CLAUDE_DEV_CHANNELS_FLAG = "--dangerously-load-development-channels"
CLAUDE_CHANNELS_FLAG = "--channels"
CHANNEL_MARKETPLACE = "carnivore"
CHANNEL_PLUGIN = "carnivore"
CHANNEL_PLUGIN_SPEC = f"{CHANNEL_PLUGIN}@{CHANNEL_MARKETPLACE}"
CHANNEL_MODE_STREAM = "1"
CHANNEL_MODE_HEADER = "header"
CHANNEL_MODE_ONLY = "only"
CHANNEL_ONLY_ARG = "--channel-only"
CHANNEL_HEADER = "X-Carnivore-Channel"
CHANNEL_HEADER_VALUE = "1"
CHANNEL_PLUGIN_HEADER = "X-Carnivore-Channel-Plugin"
CHANNEL_LAUNCH_HEADER = "X-Carnivore-Channel-Launch"
LAUNCH_PLUGIN, LAUNCH_DEV = "plugin", "dev"
TOOL_TIMEOUT_HEADER = "X-Carnivore-Tool-Timeout"

BRIDGE_SCRIPT = Path(__file__).resolve().parents[1] / "core" / "mcp_bridge" / "stdio_bridge.py"
BRIDGE_COMMAND = "python3"
PAYLOAD_PYTHON_ENV = "CARNIVORE_PAYLOAD_PYTHON"
BRIDGE_CHANNEL_ENV = "CARNIVORE_MCP_CHANNEL"
BYTECODE_ENVS = ("PYTHONPYCACHEPREFIX", "PYTHONDONTWRITEBYTECODE")

APP_INJECTED_CLAUDE_FLAGS = frozenset({CLAUDE_MCP_CONFIG_FLAG, CLAUDE_DEV_CHANNELS_FLAG, CLAUDE_CHANNELS_FLAG})


def bridge_command() -> str:
    candidate = os.environ.get(PAYLOAD_PYTHON_ENV)
    if candidate and os.path.isabs(candidate) and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return candidate
    return BRIDGE_COMMAND


def mcp_url(port: int) -> str:
    return f"http://127.0.0.1:{port}/mcp"


def spawn_env(port: int) -> Dict[str, str]:
    return {URL_ENV: mcp_url(port)}


def registration_url(pane_launch: bool, enabled: bool, port: Optional[int]) -> Optional[str]:
    if not (pane_launch and enabled and port):
        return None
    return mcp_url(port)


def _http_server_doc(channel: bool) -> dict:
    headers = {"Authorization": "Bearer ${CLOUDECODE_HOOK_TOKEN}",
               "X-Carnivore-Session": "${CLOUDECODE_SESSION_ID}"}
    headers[TOOL_TIMEOUT_HEADER] = str(CODEX_TOOL_TIMEOUT_SEC)
    if channel:
        headers[CHANNEL_HEADER] = CHANNEL_HEADER_VALUE
    return {"type": "http", "url": "${" + URL_ENV + "}", "headers": headers,
            "timeout": CODEX_TOOL_TIMEOUT_SEC * 1000}


def _stdio_server_doc(channel: bool, script: Path, mode: str = CHANNEL_MODE_STREAM) -> dict:
    env = {URL_ENV: "${" + URL_ENV + "}", "CLOUDECODE_HOOK_TOKEN": "${CLOUDECODE_HOOK_TOKEN}",
           "CLOUDECODE_SESSION_ID": "${CLOUDECODE_SESSION_ID}"}
    if channel:
        env[BRIDGE_CHANNEL_ENV] = mode
    command = bridge_command()
    if command != BRIDGE_COMMAND:
        env.update({k: os.environ[k] for k in BYTECODE_ENVS if os.environ.get(k)})
    return {"type": "stdio", "command": command, "args": [str(script)], "env": env}


def channel_plugin_server_doc(script: Path = BRIDGE_SCRIPT) -> dict:
    doc = _stdio_server_doc(False, script)
    doc["args"] = [*doc["args"], CHANNEL_ONLY_ARG]
    return doc


def claude_args(channel: bool = False, bridge_script: Optional[Path] = BRIDGE_SCRIPT, plugin_channel: bool = False) -> List[str]:
    use_bridge = bridge_script is not None and bridge_script.is_file()
    mode = CHANNEL_MODE_HEADER if plugin_channel else CHANNEL_MODE_STREAM
    server = _stdio_server_doc(channel, bridge_script, mode) if use_bridge else _http_server_doc(channel)
    doc = {"mcpServers": {SERVER_NAME: server}}
    args = [CLAUDE_MCP_CONFIG_FLAG + "=" + json.dumps(doc, separators=(",", ":"))]
    if channel and plugin_channel:
        args.append(f"{CLAUDE_CHANNELS_FLAG}=plugin:{CHANNEL_PLUGIN_SPEC}")
    elif channel:
        args.append(f"{CLAUDE_DEV_CHANNELS_FLAG}=server:{SERVER_NAME}")
    return args


def with_registration_last(registration: List[str], app_args: List[str]) -> List[str]:
    inline, rest = registration[0], registration[1:]
    at = 0
    for i, token in enumerate(app_args):
        if token.startswith(CLAUDE_MCP_CONFIG_FLAG + "="):
            at = i + 1
        elif token == CLAUDE_MCP_CONFIG_FLAG:
            at = min(i + 2, len(app_args))
    return rest + app_args[:at] + [inline] + app_args[at:]


def codex_args(url: str) -> List[str]:
    p = f"mcp_servers.{SERVER_NAME}."
    return [
        "-c", f"{p}url={json.dumps(url)}",
        "-c", f'{p}bearer_token_env_var="CLOUDECODE_HOOK_TOKEN"',
        "-c", f'{p}env_http_headers={{"X-Carnivore-Session"="CLOUDECODE_SESSION_ID"}}',
        "-c", f'{p}http_headers={{"{TOOL_TIMEOUT_HEADER}"="{CODEX_TOOL_TIMEOUT_SEC}"}}',
        "-c", f"{p}tool_timeout_sec={CODEX_TOOL_TIMEOUT_SEC}",
    ]


def codex_instruction_args(instructions: Optional[str]) -> List[str]:
    text = (instructions or "").strip()
    if not text:
        return []
    return ["-c", f"developer_instructions={json.dumps(text)}"]


def agy_server_doc(bridge_script: Optional[Path] = BRIDGE_SCRIPT) -> Optional[dict]:
    if bridge_script is None or not bridge_script.is_file():
        return None
    return {"command": bridge_command(), "args": [str(bridge_script)]}
