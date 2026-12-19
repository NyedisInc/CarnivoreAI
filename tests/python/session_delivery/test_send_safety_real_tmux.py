
from __future__ import annotations

import ast
import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, List

import pytest

from src.core import tmux_one_shot
from src.core.session_delivery import input_box, input_lock, send_guard
from src.core.session_one_shot_gate import OneShotRefused
from src.core.sessions import guarded_paste
from src.core.tmux_backend import SESSION_PREFIX, TmuxBackend
from tests import socket_guard

requires_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not on PATH")

PANE = f"{SESSION_PREFIX}t8_box"
STAND_IN = str(Path(__file__).resolve().parents[2] / "helpers" / "fake_claude_box.py")
BODY = "hello from the outbox"


@pytest.fixture
def tmux_socket():
    name = socket_guard.derive_test_socket("t8send")
    yield name
    tmux = shutil.which("tmux")
    if tmux:
        os.system(f"{tmux} -L {name} kill-server >/dev/null 2>&1")


def _backend(socket_name: str) -> TmuxBackend:
    backend = TmuxBackend.for_external(session_name=PANE, working_dir=Path(tempfile.gettempdir()), on_output=None,
                                       socket_name=socket_name)
    backend._running = True
    return backend


def _spawn(backend: TmuxBackend, *argv: str, size: tuple = (120, 40)) -> None:
    rc, _, err = backend._run_tmux_sync("new-session", "-d", "-s", PANE, "-x", str(size[0]), "-y", str(size[1]), *argv, check=False)
    assert rc == 0, err.decode("utf-8", "replace")
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if "─" in _screen(backend):
            return
        time.sleep(0.1)
    raise AssertionError("the stand-in never painted its box:\n" + _screen(backend))


def _screen(backend: TmuxBackend) -> str:
    rc, out, _ = backend._run_tmux_sync("capture-pane", "-p", "-t", PANE, check=False)
    return out.decode("utf-8", "replace") if rc == 0 else ""


def _type_in_terminal(backend: TmuxBackend, key: str) -> None:
    rc, _, err = backend._run_tmux_sync("send-keys", "-t", PANE, "-l", key, check=False)
    assert rc == 0, err.decode("utf-8", "replace")


def _stand_in(log: Path, spin: float = 0.0, input_delay: float = 0.0) -> List[str]:
    return [sys.executable, STAND_IN, "--log", str(log), "--spin", str(spin), "--input-delay", str(input_delay)]


async def _send(backend: TmuxBackend, body: str) -> None:
    await tmux_one_shot.paste_and_submit(backend, body, family=input_box.FAMILY_CLAUDE)


async def _until(predicate: Callable[[], bool], what: str, seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


@requires_tmux
def test_a_clean_send_submits_once(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    _spawn(backend, *_stand_in(tmp_path / "log"))
    asyncio.run(_send(backend, BODY))
    time.sleep(0.3)
    assert _screen(backend).count(f"SUBMITTED<{BODY}>") == 1


@requires_tmux
def test_a_key_typed_between_paste_and_enter_sends_no_enter(tmux_socket, tmp_path, monkeypatch):
    backend = _backend(tmux_socket)
    _spawn(backend, *_stand_in(tmp_path / "log"))
    real_wait_quiet = tmux_one_shot._wait_quiet

    async def quiet_then_a_stray_key(be: Any, last: bytes, guard: Any = None) -> bytes:
        stable = await real_wait_quiet(be, last, guard)
        _type_in_terminal(be, "X")
        await asyncio.sleep(0.4)
        return stable

    monkeypatch.setattr(tmux_one_shot, "_wait_quiet", quiet_then_a_stray_key)
    with pytest.raises(send_guard.PasteStoppedError) as stopped:
        asyncio.run(_send(backend, BODY))
    screen = _screen(backend)
    assert "SUBMITTED" not in screen, "an Enter went out although the box no longer equalled the body:\n" + screen
    assert stopped.value.state == send_guard.STATE_RETURNED_TO_BOX
    assert stopped.value.reason == input_lock.REASON_TERMINAL_INPUT
    assert BODY in screen


@requires_tmux
def test_a_lone_esc_aborts_at_once_and_goes_after_the_held_keys(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    log = tmp_path / "log"
    _spawn(backend, *_stand_in(log, spin=6.0))

    async def scenario() -> float:
        task = asyncio.create_task(_send(backend, BODY))
        await _until(lambda: PANE in input_lock._WINDOWS, "the send window to open")
        await asyncio.sleep(0.5)
        assert input_lock.admit(PANE, "a") is input_lock.Admission.HELD
        started = time.monotonic()
        assert input_lock.admit(PANE, "\x1b") is input_lock.Admission.HELD
        with pytest.raises(send_guard.PasteStoppedError) as stopped:
            await task
        assert stopped.value.reason == input_lock.REASON_KEY
        return time.monotonic() - started

    assert asyncio.run(scenario()) < 1.5
    time.sleep(0.3)
    reads = log.read_text().splitlines()
    assert "SUBMITTED" not in _screen(backend)
    keys = "".join(ast.literal_eval(r) for r in reads[1:])
    assert reads[0].startswith("'\\x1b[200~") and keys == "a\x1b", reads


@requires_tmux
def test_a_lone_ctrl_c_stops_the_send_as_uncertain(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    _spawn(backend, *_stand_in(tmp_path / "log", spin=6.0))

    async def scenario() -> send_guard.PasteStoppedError:
        task = asyncio.create_task(_send(backend, BODY))
        await _until(lambda: PANE in input_lock._WINDOWS, "the send window to open")
        await asyncio.sleep(0.5)
        assert input_lock.admit(PANE, "\x03") is input_lock.Admission.HELD
        with pytest.raises(send_guard.PasteStoppedError) as stopped:
            await task
        return stopped.value

    stopped = asyncio.run(scenario())
    assert stopped.state == send_guard.STATE_UNCERTAIN and stopped.reason == input_lock.REASON_KEY


@requires_tmux
@pytest.mark.parametrize("held", [("hi", "\r", "\x1b"), ("\x7f", "\x1b")], ids=["held_enter_submits_the_body", "held_backspace_cuts_the_body"])
def test_a_held_key_that_edits_or_submits_the_box_makes_the_stop_uncertain(tmux_socket, tmp_path, held):
    backend = _backend(tmux_socket)
    _spawn(backend, *_stand_in(tmp_path / "log", spin=6.0))

    async def scenario() -> send_guard.PasteStoppedError:
        task = asyncio.create_task(_send(backend, BODY))
        await _until(lambda: PANE in input_lock._WINDOWS, "the send window to open")
        await asyncio.sleep(0.5)
        for key in held:
            input_lock.admit(PANE, key)
        with pytest.raises(send_guard.PasteStoppedError) as stopped:
            await task
        return stopped.value

    stopped = asyncio.run(scenario())
    assert stopped.state == send_guard.STATE_UNCERTAIN, _screen(backend)


@requires_tmux
@pytest.mark.parametrize("held", [("hi", "\r", "\x1b"), ("\x7f", "\x1b"), ("\x03",)], ids=["enter", "backspace", "ctrl_c"])
def test_a_self_repainting_slow_pane_never_reads_as_returned_to_box_after_a_flush(tmux_socket, tmp_path, held):
    backend = _backend(tmux_socket)
    _spawn(backend, *_stand_in(tmp_path / "log", spin=6.0, input_delay=0.4))

    async def scenario() -> send_guard.PasteStoppedError:
        task = asyncio.create_task(_send(backend, BODY))
        await _until(lambda: PANE in input_lock._WINDOWS, "the send window to open")
        await asyncio.sleep(0.5)
        for key in held:
            input_lock.admit(PANE, key)
        with pytest.raises(send_guard.PasteStoppedError) as stopped:
            await task
        return stopped.value

    stopped = asyncio.run(scenario())
    assert stopped.state == send_guard.STATE_UNCERTAIN, _screen(backend)


@requires_tmux
def test_a_focus_report_is_held_but_never_aborts(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    log = tmp_path / "log"
    _spawn(backend, *_stand_in(log, spin=1.0))

    async def scenario() -> None:
        task = asyncio.create_task(_send(backend, BODY))
        await _until(lambda: PANE in input_lock._WINDOWS, "the send window to open")
        await asyncio.sleep(0.3)
        assert input_lock.admit(PANE, "\x1b[I") is input_lock.Admission.HELD
        assert not input_lock._WINDOWS[PANE].aborted
        await task

    asyncio.run(scenario())
    time.sleep(0.3)
    assert _screen(backend).count(f"SUBMITTED<{BODY}>") == 1
    assert "'\\x1b[I'" in log.read_text()


@requires_tmux
def test_the_input_box_has_three_outcomes(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    rc, _, err = backend._run_tmux_sync("new-session", "-d", "-s", PANE, "-x", "120", "-y", "40", "sleep", "30", check=False)
    assert rc == 0, err.decode()
    with pytest.raises(OneShotRefused) as unread:
        asyncio.run(guarded_paste._require_empty_box(backend))
    assert unread.value.code == guarded_paste.INPUT_BOX_UNREAD
    backend._run_tmux_sync("kill-session", "-t", PANE, check=False)
    _spawn(backend, *_stand_in(tmp_path / "log"))
    asyncio.run(guarded_paste._require_empty_box(backend))
    _type_in_terminal(backend, "draft")
    time.sleep(0.3)
    with pytest.raises(OneShotRefused) as busy:
        asyncio.run(guarded_paste._require_empty_box(backend))
    assert busy.value.code == guarded_paste.INPUT_BOX_BUSY


@requires_tmux
def test_no_box_drawn_before_the_enter_holds_the_send(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    log = tmp_path / "log"
    _spawn(backend, *_stand_in(log), "--dialog-after-paste")
    with pytest.raises(send_guard.PasteStoppedError) as stopped:
        asyncio.run(_send(backend, BODY))
    assert stopped.value.reason == input_lock.REASON_BOX_UNREAD and stopped.value.state == send_guard.STATE_UNCERTAIN
    time.sleep(0.3)
    assert "\r" not in "".join(ast.literal_eval(r) for r in log.read_text().splitlines()[1:]), "an Enter reached the pane"


@requires_tmux
def test_a_pane_with_no_declared_family_is_not_compared_with_a_box(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    _spawn(backend, *_stand_in(tmp_path / "log"), "--dialog-after-paste")
    asyncio.run(tmux_one_shot.paste_and_submit(backend, BODY))


@requires_tmux
def test_a_box_taller_than_the_pane_still_submits(tmux_socket, tmp_path):
    backend = _backend(tmux_socket)
    log = tmp_path / "log"
    _spawn(backend, *_stand_in(log), size=(40, 20))
    body = ("word " * 200)[:800].strip()
    asyncio.run(_send(backend, body))
    time.sleep(0.3)
    keys = "".join(ast.literal_eval(r) for r in log.read_text().splitlines()[1:])
    assert keys == "\r", "exactly one Enter must reach the pane"
