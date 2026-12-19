
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from typing import Iterator, List

import pytest

from tests.python.mcp.test_stdio_bridge import BRIDGE, TOKEN, FakeMcp
from src.config import mcp_launch
from src.core.mcp import protocol
from src.core.mcp_bridge import stdio_bridge

TOOLS_CHANGED = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}


class OnlyBridge:

    def __init__(self, url: str) -> None:
        env = {"PATH": os.environ.get("PATH", ""), "CARNIVORE_MCP_URL": url, "CLOUDECODE_HOOK_TOKEN": TOKEN,
               "CLOUDECODE_SESSION_ID": "ses_test"}
        self.proc = subprocess.Popen([sys.executable, str(BRIDGE), mcp_launch.CHANNEL_ONLY_ARG], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True, bufsize=1)
        self.out: "queue.Queue[dict]" = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            if line.strip():
                self.out.put(json.loads(line))

    def send(self, message: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def ask(self, msg_id: int, method: str, params: dict | None = None) -> dict:
        self.send({"jsonrpc": "2.0", "id": msg_id, "method": method, **({"params": params} if params else {})})
        return self.out.get(timeout=10)

    def close(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@pytest.fixture
def fake() -> Iterator[FakeMcp]:
    server = FakeMcp()
    server.start()
    yield server
    server.stop()


@pytest.fixture
def only(fake: FakeMcp) -> Iterator[OnlyBridge]:
    bridge = OnlyBridge(fake.url)
    yield bridge
    bridge.close()


def _posts(fake: FakeMcp) -> List[dict]:
    return [r for r in fake.requests if r["body"] != "GET"]


def test_it_declares_the_channel_capability_and_lists_no_tools_prompts_or_instructions(only: OnlyBridge) -> None:
    reply = only.ask(1, "initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert reply["capabilities"] == {"experimental": {"claude/channel": {}}}
    assert reply["serverInfo"]["name"] == "carnivore"
    assert "instructions" not in reply
    assert only.ask(2, "tools/list")["result"] == {"tools": []}
    assert only.ask(3, "prompts/list")["result"] == {"prompts": []}
    assert only.ask(4, "ping")["result"] == {}
    assert only.ask(5, "tools/call", {"name": "whoami"})["error"]["code"] == -32601


def test_a_protocol_version_the_server_does_not_support_is_never_echoed(only: OnlyBridge) -> None:
    assert only.ask(1, "initialize", {"protocolVersion": "2026-07-28"})["result"]["protocolVersion"] == protocol.SUPPORTED_VERSIONS[0]


def test_it_sends_no_post_and_streams_with_the_channel_header_once_initialized(fake: FakeMcp, only: OnlyBridge) -> None:
    only.ask(1, "initialize", {"protocolVersion": "2025-06-18"})
    time.sleep(1.0)
    assert not [r for r in fake.requests if r["body"] == "GET"], "the stream starts only after notifications/initialized"
    only.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    deadline = time.time() + 10
    while not any(r["body"] == "GET" for r in fake.requests) and time.time() < deadline:
        time.sleep(0.1)
    gets = [r for r in fake.requests if r["body"] == "GET"]
    assert gets and gets[0]["headers"]["x-carnivore-channel"] == "1"
    assert gets[0]["headers"]["x-carnivore-channel-plugin"] == "1", "the server prefers the plugin's stream for pushes"
    assert gets[0]["headers"]["authorization"] == "Bearer " + TOKEN
    event = {"jsonrpc": "2.0", "method": "notifications/claude/channel", "params": {"content": "one", "meta": {}}}
    fake.stream_events.put(TOOLS_CHANGED)
    fake.stream_events.put(event)
    assert only.out.get(timeout=10) == event
    time.sleep(0.5)
    assert _posts(fake) == [], "no POST means no server-side session, no client listing and no usage count"


def test_the_plugin_server_entry_differs_from_the_main_registration_so_claude_keeps_both() -> None:
    main = json.loads(mcp_launch.claude_args(channel=True, plugin_channel=True)[0].split("=", 1)[1])["mcpServers"]["carnivore"]
    plugin = mcp_launch.channel_plugin_server_doc()
    assert (plugin["command"], plugin["args"]) != (main["command"], main["args"])
    assert plugin["args"][-1] == mcp_launch.CHANNEL_ONLY_ARG == stdio_bridge.CHANNEL_ONLY_ARG
    assert main["env"][mcp_launch.BRIDGE_CHANNEL_ENV] == mcp_launch.CHANNEL_MODE_HEADER == stdio_bridge.MODE_HEADER
    assert (mcp_launch.CHANNEL_MODE_STREAM, mcp_launch.CHANNEL_MODE_ONLY) == (stdio_bridge.MODE_STREAM, stdio_bridge.MODE_ONLY)


def test_the_bridge_copy_of_the_supported_versions_matches_the_servers() -> None:
    assert stdio_bridge.SUPPORTED_VERSIONS == protocol.SUPPORTED_VERSIONS


def test_the_main_server_beside_the_plugin_marks_requests_but_holds_no_stream(fake: FakeMcp) -> None:
    env = {"PATH": os.environ.get("PATH", ""), "CARNIVORE_MCP_URL": fake.url, "CLOUDECODE_HOOK_TOKEN": TOKEN,
           "CLOUDECODE_SESSION_ID": "ses_test", "CARNIVORE_MCP_CHANNEL": "header"}
    proc = subprocess.Popen([sys.executable, str(BRIDGE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env, text=True)
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}) + "\n")
    proc.stdin.flush()
    proc.stdout.readline()
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    proc.stdin.flush()
    time.sleep(1.5)
    proc.stdin.close()
    proc.wait(timeout=5)
    assert not [r for r in fake.requests if r["body"] == "GET"]
    assert _posts(fake)[0]["headers"]["x-carnivore-channel"] == "1"
