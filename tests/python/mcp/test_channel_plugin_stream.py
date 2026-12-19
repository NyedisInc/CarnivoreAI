
from __future__ import annotations

import json
import os
import sys
from typing import Dict, List

import pytest
from starlette.datastructures import Headers

from src.config import agent_command as agent_command_module
from src.config import mcp_launch
from src.core.mcp import channel
from src.core.mcp_bridge import stdio_bridge

PANE = "cloude_a"
PLUGIN, DEV = mcp_launch.LAUNCH_PLUGIN, mcp_launch.LAUNCH_DEV


@pytest.fixture(autouse=True)
def plugin_not_approved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel, "plugin_approved", lambda: False)


def _approved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel, "plugin_approved", lambda: True)


def _hit(reg: channel.ChannelRegistry, *streams: channel.Stream) -> List[int]:
    reg.push(PANE, "x", {})
    return [s.queue.qsize() for s in streams]


@pytest.mark.parametrize("plugin_first", [True, False])
def test_plugin_stream_wins_in_either_open_order(plugin_first: bool) -> None:
    reg = channel.ChannelRegistry()
    if plugin_first:
        plugin, main = reg.open(PANE, "s", plugin=True), reg.open(PANE, "s", launch=DEV)
    else:
        main, plugin = reg.open(PANE, "s", launch=DEV), reg.open(PANE, "s", plugin=True)
    assert _hit(reg, plugin, main) == [1, 0]


def test_newest_plugin_stream_wins_among_plugin_streams() -> None:
    reg = channel.ChannelRegistry()
    old, new = reg.open(PANE, "s", plugin=True), reg.open(PANE, "s", plugin=True)
    assert _hit(reg, new, old) == [1, 0]


def test_dev_flag_streams_only_behave_as_before() -> None:
    reg = channel.ChannelRegistry()
    old, new = reg.open(PANE, "s"), reg.open(PANE, "s", launch=DEV)
    assert _hit(reg, new, old) == [1, 0]
    reg.close(new)
    assert _hit(reg, old) == [1]
    reg.close(old)
    assert not reg.push(PANE, "z", {}) and not reg.is_open(PANE)


def test_plugin_closed_while_main_stays_declines_however_long_it_has_been(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(channel.time, "monotonic", lambda: clock[0])
    reg = channel.ChannelRegistry()
    plugin, main = reg.open(PANE, "s", plugin=True), reg.open(PANE, "s", launch=PLUGIN)
    reg.close(plugin)
    clock[0] += 3600
    assert not reg.push(PANE, "x", {}) and main.queue.qsize() == 0 and not reg.is_open(PANE)


@pytest.mark.parametrize("plugin_first", [True, False])
def test_after_a_server_restart_a_declared_plugin_main_never_takes_the_push(plugin_first: bool) -> None:
    reg = channel.ChannelRegistry()
    main = reg.open(PANE, "s", launch=PLUGIN)
    assert not reg.push(PANE, "x", {}) and main.queue.qsize() == 0
    plugin = reg.open(PANE, "s", plugin=True)
    assert _hit(reg, plugin, main) == [1, 0]
    if not plugin_first:
        reg.close(plugin)
        assert not reg.push(PANE, "y", {}) and main.queue.qsize() == 0


def test_an_undeclared_main_stream_declines_while_the_approved_plugin_is_in_use(monkeypatch: pytest.MonkeyPatch) -> None:
    _approved(monkeypatch)
    reg = channel.ChannelRegistry()
    main = reg.open(PANE, "s")
    assert not reg.push(PANE, "x", {}) and main.queue.qsize() == 0 and not reg.is_open(PANE)


def test_a_declared_dev_launch_still_pushes_while_the_plugin_is_approved(monkeypatch: pytest.MonkeyPatch) -> None:
    _approved(monkeypatch)
    reg = channel.ChannelRegistry()
    main = reg.open(PANE, "s", launch=DEV)
    assert _hit(reg, main) == [1]


def test_another_pane_is_unaffected_by_a_plugin_stream() -> None:
    reg = channel.ChannelRegistry()
    reg.open(PANE, "s", plugin=True)
    other = reg.open("cloude_b", "s")
    assert reg.push("cloude_b", "x", {}) and other.queue.qsize() == 1


def test_header_constants_agree_across_launch_bridge_and_server() -> None:
    assert mcp_launch.CHANNEL_PLUGIN_HEADER == stdio_bridge.CHANNEL_PLUGIN_HEADER
    assert mcp_launch.CHANNEL_LAUNCH_HEADER == stdio_bridge.CHANNEL_LAUNCH_HEADER
    assert (mcp_launch.LAUNCH_PLUGIN, mcp_launch.LAUNCH_DEV) == (stdio_bridge.LAUNCH_PLUGIN, stdio_bridge.LAUNCH_DEV)
    argv = mcp_launch.claude_args(channel=True, plugin_channel=True)
    assert stdio_bridge.LAUNCH_PLUGIN_ARG in argv
    assert stdio_bridge.LAUNCH_DEV_ARG in mcp_launch.claude_args(channel=True)
    one = {mcp_launch.CHANNEL_PLUGIN_HEADER.lower(): "1", mcp_launch.CHANNEL_LAUNCH_HEADER.lower(): PLUGIN}
    assert channel.plugin_requested(Headers(one)) and channel.launch_declared(Headers(one)) == PLUGIN
    assert not channel.plugin_requested(Headers({})) and channel.launch_declared(Headers({})) is None


@pytest.mark.parametrize("argv, expected", [
    ([sys.executable, "claude", mcp_launch.CLAUDE_CHANNELS_FLAG + "=plugin:carnivore@carnivore"], PLUGIN),
    ([sys.executable, "claude", "--dangerously-load-development-channels=server:carnivore"], DEV),
    ([sys.executable, "claude", "--model", "x"], None)])
def test_the_bridge_reads_how_its_claude_was_launched_from_the_parents_argv(argv: List[str], expected: str | None) -> None:
    import subprocess
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", *argv[1:]])
    try:
        assert stdio_bridge.launch_kind(proc.pid) == expected
    finally:
        proc.kill()
        proc.wait()
    assert stdio_bridge.launch_kind(2 ** 22 + 12345) is None



def _build(monkeypatch: pytest.MonkeyPatch, tmp_path, *, plugin: bool, extra: List[str] | None = None) -> List[str]:
    shared = tmp_path / "carnivore-mcp.json"
    shared.write_text(json.dumps({"mcpServers": {"carnivore": {"type": "stdio", "command": "x", "args": [],
                                                                "env": {"CARNIVORE_MCP_CHANNEL": "1"}}}}))
    monkeypatch.setenv("CARNIVORE_SHARED_MCP_PATH", str(shared))
    monkeypatch.setattr(agent_command_module, "mcp_config_args", lambda: [f"--mcp-config={shared}"])
    from src.core.channel_plugin import launch_choice
    monkeypatch.setattr(launch_choice, "plugin_args", lambda args, _state: list(args) if plugin else None)
    return agent_command_module._with_claude_registration(["--mcp-config=" + str(shared), *(extra or [])], True, lambda: str(tmp_path))


@pytest.mark.parametrize("plugin", [True, False])
def test_the_inline_registration_comes_after_the_shared_file_so_its_mode_wins(monkeypatch, tmp_path, plugin: bool) -> None:
    argv = _build(monkeypatch, tmp_path, plugin=plugin)
    configs = [t for t in argv if t.startswith("--mcp-config=")]
    assert len(configs) == 2 and configs[0].endswith("carnivore-mcp.json") and configs[1].startswith("--mcp-config={")
    mode = json.loads(configs[1].split("=", 1)[1])["mcpServers"]["carnivore"]["env"][mcp_launch.BRIDGE_CHANNEL_ENV]
    assert mode == (mcp_launch.CHANNEL_MODE_HEADER if plugin else mcp_launch.CHANNEL_MODE_STREAM)
    assert any(t.startswith(("--channels=", "--dangerously-load-development-channels=")) for t in argv)


def test_the_inline_registration_also_follows_a_space_form_config_from_the_caller(monkeypatch, tmp_path) -> None:
    argv = _build(monkeypatch, tmp_path, plugin=True, extra=["--mcp-config", "/x/other.json", "--resume", "u"])
    assert argv.index("/x/other.json") < max(i for i, t in enumerate(argv) if t.startswith("--mcp-config={"))
    assert argv[-2:] == ["--resume", "u"], "everything after the configs keeps its place"
