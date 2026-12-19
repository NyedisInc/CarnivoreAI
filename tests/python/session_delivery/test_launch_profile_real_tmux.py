from __future__ import annotations

import ast
import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.config import wrapper_reader
from src.core.sessions import guarded_paste
from src.core.tmux_backend import SESSION_PREFIX, TmuxBackend
from tests import socket_guard
from tests.python.session_delivery.test_send_safety_real_tmux import PANE, _backend, _screen, _spawn, _stand_in, requires_tmux
from tests.python.tmux_one_shot.test_swarm_submit_real_tmux import STAND_IN as PLACEHOLDER_STAND_IN

PROFILE = "claude-skip-permissions"


@pytest.fixture(autouse=True)
def _wrappers(monkeypatch):
    monkeypatch.setattr(wrapper_reader, "configured_wrappers", lambda: [{"id": PROFILE, "family": "claude"}])


@pytest.fixture
def tmux_socket():
    name = socket_guard.derive_test_socket("t3545")
    yield name
    if shutil.which("tmux"):
        os.system(f"{shutil.which('tmux')} -L {name} kill-server >/dev/null 2>&1")


def _gated(backend: TmuxBackend, text: str, option: bool) -> guarded_paste.GatedBody:
    async def gate() -> None:
        return None

    clean = SimpleNamespace(text=text, byte_length=len(text.encode()), stripped_count=0)
    extra = {"require_empty_input": True} if option else {}
    return guarded_paste.GatedBody(SimpleNamespace(tmux_session=PANE, agent_type=PROFILE), backend, clean, gate, None, None, None,
                                   agent_type=PROFILE, **extra)


def _enters(log: Path) -> str:
    return "".join(ast.literal_eval(r) for r in log.read_text().splitlines()[1:])


@requires_tmux
@pytest.mark.parametrize("option", [False, True])
@pytest.mark.parametrize("shape, body, size", [
    ("multi-line", "first line\nsecond line\nthird", (120, 40)),
    ("unicode and trailing spaces", "café naïve 日本語 ✓   ", (120, 40)),
    ("taller than the pane", ("word " * 200)[:800].strip(), (40, 20)),
])
def test_an_ordinary_send_is_delivered_once(tmux_socket, tmp_path, shape, body, size, option):
    backend, log = _backend(tmux_socket), tmp_path / "log"
    _spawn(backend, *_stand_in(log), size=size)
    asyncio.run(guarded_paste.paste_gated(_gated(backend, body, option), "ses_1"))
    time.sleep(0.3)
    assert _enters(log) == "\r", f"{shape}: exactly one Enter must reach the pane"


@requires_tmux
@pytest.mark.parametrize("option", [False, True])
def test_a_long_body_that_collapses_to_a_placeholder_is_delivered_once(tmux_socket, tmp_path, option):
    name = f"{SESSION_PREFIX}t3545ph"
    script, log = tmp_path / "standin.py", tmp_path / "log.txt"
    script.write_text(PLACEHOLDER_STAND_IN)
    backend = TmuxBackend.for_external(session_name=name, working_dir=Path(tempfile.gettempdir()), on_output=None, socket_name=tmux_socket)
    backend._running = True
    rc, _, err = backend._run_tmux_sync("new-session", "-d", "-s", name, "-x", "120", "-y", "40", sys.executable, str(script), str(log), check=False)
    assert rc == 0, err
    time.sleep(0.8)
    body = "\n".join(f"line {i} " + "x" * 200 for i in range(8)) + "\nfooter-one"
    gated = _gated(backend, body, option)
    gated.session.tmux_session = name
    asyncio.run(guarded_paste.paste_gated(gated, "ses_1"))
    time.sleep(0.3)
    submits = [ln for ln in log.read_text().splitlines() if ln.startswith("SUBMIT")]
    assert submits == ["SUBMIT copies=1"], log.read_text()
