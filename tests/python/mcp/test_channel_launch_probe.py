
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional

import pytest

from src.core import claude_resume_argv
from src.core.claude_resume_argv import ProcessRow
from src.core.machine_stats import libproc_snapshot
from src.core.mcp import channel, channel_launch_probe as probe
from src.config import mcp_launch

PANE = "cloude_old"
PLUGIN_CMD = "claude --channels=plugin:carnivore@carnivore --model x"
DEV_CMD = "claude --dangerously-load-development-channels=server:carnivore"


@pytest.fixture(autouse=True)
def plugin_in_use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel, "plugin_approved", lambda: True)


def _rows(command: str) -> List[ProcessRow]:
    return [ProcessRow(1, 0, "launchd"), ProcessRow(100, 1, "-zsh"), ProcessRow(101, 100, command), ProcessRow(102, 101, "python3 bridge.py")]


def _read(command: Optional[str], pane_pid: Optional[int] = 100) -> Optional[str]:
    table = (lambda *a, **k: None) if command is None else (lambda *a, **k: _rows(command))
    return probe.launch_from_pane(PANE, "cloude", pane_pid=lambda *a, **k: pane_pid, table=table)


def test_a_dev_argv_makes_an_undeclared_stream_push() -> None:
    reg = channel.ChannelRegistry()
    stream = reg.open(PANE, "s")
    assert not reg.push(PANE, "x", {}), "unknown while the approved plugin is in use: paste"
    reg.apply_pane_launch(stream, _read(DEV_CMD))
    assert reg.push(PANE, "x", {}) and stream.queue.qsize() == 1


def test_a_plugin_argv_keeps_every_undeclared_stream_of_the_pane_pasting() -> None:
    reg = channel.ChannelRegistry()
    one, two = reg.open(PANE, "s"), reg.open(PANE, "s")
    for stream in (one, two):
        reg.apply_pane_launch(stream, _read(PLUGIN_CMD))
    assert not reg.push(PANE, "x", {}) and one.queue.qsize() == two.queue.qsize() == 0


@pytest.mark.parametrize("command, pane_pid", [(None, 100), (DEV_CMD, None), ("claude --model x", 100), ("vim", 100)])
def test_an_unreadable_argv_leaves_the_unknown_rule_and_pastes_when_the_plugin_is_in_use(command, pane_pid) -> None:
    reg = channel.ChannelRegistry()
    stream = reg.open(PANE, "s")
    reg.apply_pane_launch(stream, _read(command, pane_pid))
    assert not reg.push(PANE, "x", {}) and stream.queue.qsize() == 0


def test_a_declared_stream_is_not_overridden_and_a_plugin_stream_is_never_demoted() -> None:
    reg = channel.ChannelRegistry()
    plugin = reg.open(PANE, "s", plugin=True)
    reg.apply_pane_launch(plugin, probe.LAUNCH_PLUGIN)
    assert plugin.eligible and reg.push(PANE, "x", {})


def test_many_opens_share_one_process_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    takes: List[int] = []

    def take() -> list:
        takes.append(1)
        return [libproc_snapshot.SnapRow(r.pid, r.ppid, 501, (0, 0), r.command) for r in _rows(DEV_CMD)]

    monkeypatch.setattr(libproc_snapshot, "_take", take)
    monkeypatch.setattr(libproc_snapshot, "_snap", None)
    monkeypatch.setattr(libproc_snapshot, "_snap_at", -1e9)
    monkeypatch.setattr(claude_resume_argv, "_share_text", None)
    with ThreadPoolExecutor(max_workers=24) as pool:
        kinds = list(pool.map(lambda _i: probe.launch_from_pane(PANE, "cloude", pane_pid=lambda *a, **k: 100), range(48)))
    assert len(takes) == 1 and set(kinds) == {mcp_launch.LAUNCH_DEV}


def test_the_stream_is_registered_at_once_and_resolved_in_the_background() -> None:
    async def run() -> None:
        reg = channel.ChannelRegistry()
        release = asyncio.Event()
        loop = asyncio.get_running_loop()

        def slow() -> str:
            asyncio.run_coroutine_threadsafe(asyncio.sleep(0), loop).result()
            while not release.is_set():
                pass
            return mcp_launch.LAUNCH_DEV

        body = channel.stream_events(PANE, "s", registry=reg, max_s=5, keepalive_s=5, resolve=slow)
        assert (await body.__anext__()).startswith("retry:")
        assert reg.count() == 1 and not reg.push(PANE, "x", {}), "open, but still unknown: paste"
        release.set()
        for _ in range(100):
            if reg.is_open(PANE):
                break
            await asyncio.sleep(0.05)
        assert reg.push(PANE, "y", {})
        await body.aclose()
        assert reg.count() == 0

    asyncio.run(run())


def test_a_probe_that_raises_never_breaks_the_stream() -> None:
    async def run() -> None:
        reg = channel.ChannelRegistry()

        def boom() -> str:
            raise OSError("ps gone")

        body = channel.stream_events(PANE, "s", registry=reg, max_s=5, keepalive_s=5, resolve=boom)
        assert (await body.__anext__()).startswith("retry:")
        await asyncio.sleep(0.2)
        assert reg.count() == 1 and not reg.is_open(PANE)
        await body.aclose()

    asyncio.run(run())
