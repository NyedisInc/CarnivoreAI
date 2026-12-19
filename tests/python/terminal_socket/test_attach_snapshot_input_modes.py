
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_modes_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_modes_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.core.tmux_backend import TmuxBackend
from tests.socket_guard import derive_test_socket

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not on PATH")

_NAME = "modes"


def _tmux(socket: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["tmux", "-L", socket, "-f", "/dev/null", *args], capture_output=True, text=True, timeout=10)


def _pane(socket: str, script: str) -> TmuxBackend:
    started = _tmux(socket, "new-session", "-d", "-s", _NAME, "-x", "80", "-y", "24", script)
    assert started.returncode == 0, started.stderr
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if "ready" in _tmux(socket, "capture-pane", "-p", "-t", f"={_NAME}:").stdout:
            break
        time.sleep(0.05)
    return TmuxBackend.for_external(session_name=_NAME, working_dir=Path.home(), on_output=None, socket_name=socket)


@pytest.fixture
def socket():
    name = derive_test_socket("modes")
    yield name
    _tmux(name, "kill-server")


def test_a_pane_in_application_cursor_mode_hands_that_mode_to_the_attaching_client(socket: str) -> None:
    backend = _pane(socket, "printf '\\033[?1h\\033=ready'; sleep 30")
    _alt, screen = backend.capture_attach_snapshot()
    assert b"ready" in screen
    assert b"\x1b[?1h" in screen
    assert b"\x1b=" in screen


def test_a_pane_in_normal_mode_resets_a_stale_client_mode(socket: str) -> None:
    backend = _pane(socket, "printf 'ready'; sleep 30")
    _alt, screen = backend.capture_attach_snapshot()
    assert b"\x1b[?1l" in screen and b"\x1b>" in screen
    assert b"\x1b[?1h" not in screen
    assert backend._last_attach_mouse_sgr is False


def test_a_pane_with_sgr_mouse_tracking_reports_mouse_sgr_on_attach(socket: str) -> None:
    backend = _pane(socket, "printf '\\033[?1049h\\033[?1003h\\033[?1006hready'; sleep 30")
    alt, screen = backend.capture_attach_snapshot()
    assert alt is True
    assert b"ready" in screen
    assert backend._last_attach_mouse_sgr is True


@pytest.mark.asyncio
async def test_both_cursor_key_forms_reach_the_program_byte_for_byte(socket: str, tmp_path: Path) -> None:
    out = tmp_path / "keys.bin"
    backend = _pane(socket, f"stty raw -echo; printf ready; head -c 6 > {out}; sleep 30")
    backend._running = True
    for keys in (b"\x1b[C", b"\x1bOC"):
        await backend.write(keys)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and (not out.exists() or out.stat().st_size < 6):
        time.sleep(0.05)
    assert out.read_bytes() == b"\x1b[C\x1bOC"
