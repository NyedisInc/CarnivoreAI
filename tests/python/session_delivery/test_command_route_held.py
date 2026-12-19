
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.api import session_input_routes as routes
from src.core.session_delivery import input_lock
from src.models import CommandRequest


class Manager:

    def __init__(self) -> None:
        self.sent = []

    def tmux_name_for(self, session_id):
        return "carnivore_c"

    async def send_command(self, command, session_id=None):
        self.sent.append(command)
        return True


@pytest.fixture(autouse=True)
def _gates(monkeypatch):
    async def clear(_request):
        return "ses_1"

    async def free(*_a, **_k):
        return None

    monkeypatch.setattr(routes, "_refuse_open_dialog", clear)
    monkeypatch.setattr(routes, "live_hold_check", free)
    input_lock._WINDOWS.clear()
    yield
    input_lock._WINDOWS.clear()


def _call(manager: Manager):
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_manager=manager)))
    return asyncio.run(routes.send_command(request, CommandRequest(command="ls")))


def test_a_command_during_a_send_waits_for_its_release():
    manager = Manager()
    window = input_lock.open_window("carnivore_c")
    _call(manager)
    assert manager.sent == [], "nothing may reach the pane while the send holds the window"

    async def release():
        await input_lock.close_window(window, lambda keys: asyncio.sleep(0))

    asyncio.run(release())
    assert manager.sent == ["ls"]


def test_a_command_with_no_send_running_goes_straight_through():
    manager = Manager()
    _call(manager)
    assert manager.sent == ["ls"]
