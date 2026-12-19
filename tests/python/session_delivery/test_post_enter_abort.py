
from __future__ import annotations

import asyncio
from typing import Optional

import pytest

from src.core import tmux_one_shot
from src.core.session_delivery import input_box, input_lock
from src.core.session_delivery.send_guard import SendGuard

RULE = "─" * 40
BODY = "hello"
TMUX = "carnivore_post_enter"


class SubmittingBackend:

    tmux_session = TMUX

    def __init__(self) -> None:
        self.box = BODY
        self.enters = 0

    async def _run_tmux(self, *args: str, check: bool = True):
        return 0, f"status\n{RULE}\n❯ {self.box}\n{RULE}\nfooter".encode(), b""

    async def _write_via_hex_keys(self, data: bytes) -> None:
        self.enters += 1
        self.box = ""
        input_lock.abort_send(TMUX, input_lock.REASON_KEY)


@pytest.fixture(autouse=True)
def _clean_windows(monkeypatch):
    input_lock._WINDOWS.clear()
    monkeypatch.setattr(tmux_one_shot, "SUBMIT_POLL_SECONDS", 0.001)
    yield
    input_lock._WINDOWS.clear()


def test_an_abort_after_an_enter_that_emptied_the_box_reports_a_submit_not_a_stop():
    backend = SubmittingBackend()
    guard = SendGuard(backend, input_lock.open_window(TMUX), BODY, input_box.FAMILY_CLAUDE)
    presses = asyncio.run(tmux_one_shot._submit_verified(backend, b"baseline", None, guard))
    assert presses == 1 and backend.enters == 1


class MidTurnBackend:

    tmux_session = TMUX

    def __init__(self, last_enter: int) -> None:
        self.last_enter, self.fired, self.enters = last_enter, False, 0

    async def _run_tmux(self, *args: str, check: bool = True):
        out = f"status\n{RULE}\n❯ {BODY if not self.fired else ''}\n{RULE}\nfooter".encode()
        if self.enters >= self.last_enter and not self.fired:
            self.fired = True
            input_lock.abort_send(TMUX, input_lock.REASON_KEY)
        return 0, out, b""

    async def _write_via_hex_keys(self, data: bytes) -> None:
        self.enters += 1


class NeverLanded:

    snippet = "x"

    def landed(self, capture) -> bool:
        return False


def test_an_abort_during_the_mid_turn_grace_wait_with_an_emptied_box_reports_a_submit_not_a_stop(monkeypatch):
    monkeypatch.setattr(tmux_one_shot, "SUBMIT_VERIFY_SECONDS", 0.0)
    monkeypatch.setattr(tmux_one_shot, "DELIVERY_GRACE_SECONDS", 5.0)
    backend = MidTurnBackend(last_enter=tmux_one_shot.SUBMIT_ATTEMPTS)
    guard = SendGuard(backend, input_lock.open_window(TMUX), BODY, input_box.FAMILY_CLAUDE)
    presses = asyncio.run(tmux_one_shot._submit_verified(backend, b"baseline", NeverLanded(), guard))
    assert presses == tmux_one_shot.SUBMIT_ATTEMPTS and backend.enters == tmux_one_shot.SUBMIT_ATTEMPTS
