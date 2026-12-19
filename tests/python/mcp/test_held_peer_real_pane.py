
from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.mcp import held_peer_gate
from tests.socket_guard import TEST_SOCKET_NAME

SHOTS = Path(__file__).resolve().parents[2] / "fixtures" / "startup_screens"


@pytest.fixture()
def tmux_socket():
    name = TEST_SOCKET_NAME
    yield name
    subprocess.run(["tmux", "-L", name, "kill-server"], capture_output=True, check=False)


def _pane(socket: str, command: str) -> None:
    subprocess.run(["tmux", "-L", socket, "new-session", "-d", "-s", "p", "-x", "100", "-y", "44", command], check=True)
    time.sleep(1.0)


def _shows(socket: str, session: str = "p") -> bool:
    app = SimpleNamespace(state=SimpleNamespace(session_manager=SimpleNamespace(tmux_socket_name=lambda: socket)))
    return asyncio.run(held_peer_gate.shows_held_peer_message(app, SimpleNamespace(tmux_session=session)))


def test_a_real_shell_pane_lets_keys_through(tmux_socket) -> None:
    _pane(tmux_socket, "sh -c 'echo ready; sleep 30'")
    assert _shows(tmux_socket) is False


@pytest.mark.parametrize("name", ["held-plain-100x45.txt", "held-clipped-44x9.txt", "held-always-44x44.txt"])
def test_a_real_pane_showing_a_held_screen_waits_for_the_owner(tmux_socket, name) -> None:
    _pane(tmux_socket, f"sh -c 'cat {SHOTS / name}; sleep 30'")
    assert _shows(tmux_socket) is True


def test_a_missing_pane_is_unreadable_and_waits(tmux_socket) -> None:
    _pane(tmux_socket, "sh -c 'sleep 30'")
    assert _shows(tmux_socket, "nope") is True
