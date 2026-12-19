
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

from src.core import tmux_one_shot
from src.core.messaging import events
from src.core.session_delivery import input_box
from src.core.session_delivery.box_guard import PasteBoxBusyError
from src.core.session_delivery.draft_retry import DraftRetry
from src.core.sessions import channel_delivery
from src.core.sessions.guarded_paste import PasteRefused
from src.core.tmux_backend import SESSION_PREFIX, TmuxBackend
from tests import socket_guard

from .conftest import UUID_A, bind, received, rows

requires_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not on PATH")
PANE = f"{SESSION_PREFIX}box_busy_real"
STAND_IN = str(Path(__file__).resolve().parents[2] / "helpers" / "fake_claude_box.py")


@pytest.fixture
def tmux_socket():
    name = socket_guard.derive_test_socket("boxbusy")
    yield name
    tmux = shutil.which("tmux")
    if tmux:
        os.system(f"{tmux} -L {name} kill-server >/dev/null 2>&1")


def _screen(backend: TmuxBackend) -> str:
    rc, out, _ = backend._run_tmux_sync("capture-pane", "-p", "-t", PANE, check=False)
    return out.decode("utf-8", "replace") if rc == 0 else ""


def _keys(backend: TmuxBackend, *keys: str, literal: bool = True) -> None:
    flag = ["-l"] if literal else []
    rc, _, err = backend._run_tmux_sync("send-keys", "-t", PANE, *flag, *keys, check=False)
    assert rc == 0, err.decode("utf-8", "replace")


@requires_tmux
def test_a_draft_holds_the_text_then_clearing_it_delivers_the_text_exactly_once(world, tmux_socket, monkeypatch):
    backend = TmuxBackend.for_external(session_name=PANE, working_dir=Path(tempfile.gettempdir()), on_output=None,
                                       socket_name=tmux_socket)
    backend._running = True
    rc, _, err = backend._run_tmux_sync("new-session", "-d", "-s", PANE, "-x", "120", "-y", "40", sys.executable, STAND_IN, check=False)
    assert rc == 0, err.decode()
    deadline = time.monotonic() + 10
    while "─" not in _screen(backend) and time.monotonic() < deadline:
        time.sleep(0.1)
    _keys(backend, "half a line")
    time.sleep(0.4)
    assert "half a line" in _screen(backend)

    async def deliver(app_state, session_id, text, meta=None, *, fresh_dialog_check=False):
        try:
            await tmux_one_shot.paste_and_submit(backend, text, family=input_box.FAMILY_CLAUDE, require_empty_input=True)
        except PasteBoxBusyError as exc:
            raise PasteRefused("input_box_busy", str(exc)) from exc
        return channel_delivery.DeliveryResponse(pasted_bytes=len(text), submitted=True, delivered_via="paste", sent_text=text)

    monkeypatch.setattr(channel_delivery, "deliver_through_gates", deliver)
    world.rt.drainer._draft_retry = DraftRetry(lambda key: world.rt.drainer.wake(key), (0.3, 0.3, 0.3, 0.3))
    bind(world, UUID_A, default=True)

    async def scenario() -> None:
        await events.handle_event(world.rt, world.rt.providers[world.pid], received(1, "ship the build please"))
        await world.rt.drainer.drain(UUID_A)
        assert [r["reason"] for r in rows("held")] == ["input_box_busy"]
        assert "SUBMITTED" not in _screen(backend) and "half a line" in _screen(backend)
        _keys(backend, "C-c", literal=False)
        deadline = time.monotonic() + 8
        while not rows("delivered") and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        await asyncio.sleep(1.0)

    asyncio.run(scenario())
    screen = _screen(backend)
    assert screen.count("SUBMITTED<") == 1 and "ship the build please" in screen
    assert "half a line" not in screen.replace("SUBMITTED", "")
    notices = [s["text"] for s in world.provider.sent if s["text"].startswith("held for")]
    assert len(notices) == 1 and "unsent words in its input box" in notices[0]
