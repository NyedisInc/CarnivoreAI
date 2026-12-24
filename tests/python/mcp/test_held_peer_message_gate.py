
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from src.core.approvals.extract import extract_dialog
from src.core.mcp import beast_mode, held_peer_gate, key_gate, pending, write_tools
from tests.python.mcp.test_beast_full_control import FINGERPRINT, SEEN, _call, world  # noqa: F401

SHOTS = Path(__file__).resolve().parents[2] / "fixtures" / "startup_screens"
REAL = sorted(SHOTS.glob("held-plain-*.txt"))


@pytest.mark.parametrize("path", REAL, ids=lambda p: p.name)
@pytest.mark.parametrize("choice", [{"plain": "yes"}, {"option": "Yes"}, {"option": "Deliver this message to Claude"}])
def test_an_agent_answer_on_the_screen_waits_for_the_owner_at_every_width(world, path, choice) -> None:  # noqa: F811
    calls, armed = world
    armed["on"] = True
    dialog = extract_dialog(path.read_text(), "claude")
    assert dialog is not None
    SEEN["ses_cloude_b"] = dialog.to_dict()
    held = _call("session_dialog_answer", {"target": "cloude_b", "fingerprint": dialog.fingerprint, "choice": choice})
    assert "pending" in str(held) and calls == []
    assert asyncio.run(beast_mode.approve_pending()) == 0, "arming never approves an answer on this screen"


@pytest.fixture()
def keys(world, monkeypatch):  # noqa: F811
    sent: list = []
    pane = {"text": "just a prompt\n❯ "}

    async def do_send(app, target_id, epoch, data, seen=None):
        sent.append((target_id, data))
        return {"ok": True}

    async def pane_text(app, info):
        return pane["text"]

    async def no_dialog(app, info, data=b""):
        return key_gate.Pane()

    monkeypatch.setattr(key_gate, "look", no_dialog)
    monkeypatch.setattr(write_tools, "_do_send_keys", do_send)
    monkeypatch.setattr(held_peer_gate, "pane_text", pane_text)
    return sent, pane, world


def test_send_keys_at_another_session_showing_the_screen_waits_for_the_owner_with_beast_on(keys) -> None:
    sent, pane, (calls, armed) = keys
    armed["on"] = True
    pane["text"] = REAL[0].read_text()
    held = _call("session_send_keys", {"target": "cloude_b", "keys": ["Down", "Enter"]})
    assert "pending" in str(held) and sent == []
    assert asyncio.run(beast_mode.approve_pending()) == 0 and sent == []
    assert [i["action"] for i in pending.get_store().list()] == ["session_send_keys"]


def test_send_keys_at_another_session_not_showing_the_screen_is_unchanged(keys) -> None:
    sent, pane, (calls, armed) = keys
    armed["on"] = True
    answer = _call("session_send_keys", {"target": "cloude_b", "keys": ["Down"]})
    assert "pending" not in str(answer) and len(sent) == 1


@pytest.mark.parametrize("path", sorted(SHOTS.glob("held-clipped-*.txt")) + sorted(SHOTS.glob("held-always-*.txt")), ids=lambda p: p.name)
def test_send_keys_waits_on_the_short_pane_and_always_deliver_screens_too(keys, path) -> None:
    sent, pane, (calls, armed) = keys
    armed["on"] = True
    pane["text"] = path.read_text()
    held = _call("session_send_keys", {"target": "cloude_b", "keys": ["Enter"]})
    assert "pending" in str(held) and sent == []
    assert asyncio.run(beast_mode.approve_pending()) == 0 and sent == []


@pytest.mark.parametrize("failure", [None, OSError("tmux gone"), AttributeError("no socket")])
def test_send_keys_with_an_unreadable_pane_waits_for_the_owner(keys, monkeypatch, failure) -> None:
    sent, pane, (calls, armed) = keys
    armed["on"] = True

    async def unread(app, info):
        if failure is not None:
            raise failure
        return None

    monkeypatch.setattr(held_peer_gate, "pane_text", unread)
    held = _call("session_send_keys", {"target": "cloude_b", "keys": ["Down"]})
    assert "pending" in str(held) and sent == []
    assert asyncio.run(beast_mode.approve_pending()) == 0 and sent == []


def test_interrupt_at_another_session_showing_the_screen_waits_for_the_owner(keys, monkeypatch) -> None:
    from src.api import session_interrupt_routes
    from src.models.background_work import InterruptResponse

    sent, pane, (calls, armed) = keys
    armed["on"] = True
    seen: list = []

    async def interrupt(request, session_id, body):
        seen.append(session_id)
        return InterruptResponse.model_construct(sent=True)

    monkeypatch.setattr(session_interrupt_routes, "interrupt_session", interrupt)
    pane["text"] = REAL[0].read_text()
    assert "pending" in str(_call("session_interrupt", {"target": "cloude_b"})) and seen == []
    assert asyncio.run(beast_mode.approve_pending()) == 0 and seen == []
    pane["text"] = "just a prompt\n❯ "
    assert "pending" not in str(_call("session_interrupt", {"target": "cloude_b"})) and seen == ["ses_cloude_b"]
