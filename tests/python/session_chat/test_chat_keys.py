
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core.approvals import dialog_gate
from src.core.session_chat import keys
from src.core.session_chat.ports import ChatRefused, Subject, Target
from src.core.session_delivery import input_lock
from src.core.timeline import gate
from src.plugins.sessionchat import routes


class Manager:

    def __init__(self) -> None:
        self.written: List[Any] = []

    def tmux_name_for(self, session_id: str) -> str:
        return "carnivore_" + session_id

    async def send_input(self, data: str, session_id: str) -> bool:
        self.written.append((session_id, data))
        return True


class Host:

    def __init__(self) -> None:
        self.cards = {"u1": Target("ses_1", False, False), "u2": Target("ses_2", True, False)}

    async def resolve(self, key: str) -> Subject:
        if key not in ("ses_1", "ses_2"):
            raise ChatRefused("session_not_found", "no such session")
        return Subject("u1" if key == "ses_1" else "u2", "claude")

    async def target(self, session_uuid: str) -> Any:
        return self.cards.get(session_uuid)


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    verdict = {"now": dialog_gate.CLEAR}

    async def fake_verdict(app_state: Any, session_id: str, **_: Any) -> str:
        return verdict["now"]

    monkeypatch.setattr(keys, "dialog_verdict", fake_verdict)
    manager = Manager()
    app = SimpleNamespace(state=SimpleNamespace(session_manager=manager))
    return SimpleNamespace(manager=manager, app=app, host=Host(), verdict=verdict)


def press(rig: Any, key: str, name: str) -> Any:
    return asyncio.run(keys.press_key(rig.host, rig.app, key, name))


def test_a_clear_pane_gets_the_key(rig: Any) -> None:
    assert press(rig, "ses_1", "ENTER") == {"sent": True}
    assert rig.manager.written == [("ses_1", "\r")]


@pytest.mark.parametrize("verdict,code", [(dialog_gate.OPEN, "pane_dialog_open"), (dialog_gate.UNREADABLE, "dialog_unreadable")])
def test_an_open_dialog_or_an_unreadable_pane_writes_nothing(rig: Any, verdict: str, code: str) -> None:
    rig.verdict["now"] = verdict
    with pytest.raises(ChatRefused) as refused:
        press(rig, "ses_1", "ENTER")
    assert refused.value.code == code and rig.manager.written == []


def test_the_verdict_is_asked_at_send_time_every_time(rig: Any) -> None:
    press(rig, "ses_1", "DOWN")
    rig.verdict["now"] = dialog_gate.OPEN
    with pytest.raises(ChatRefused):
        press(rig, "ses_1", "DOWN")
    assert rig.manager.written == [("ses_1", "\x1b[B")]


def test_an_unknown_key_session_or_a_sleeping_one_refuses(rig: Any) -> None:
    for key, name, code in (("ses_1", "F5", "key_unknown"), ("ses_gone", "UP", "session_not_found"), ("ses_2", "UP", "session_not_running")):
        with pytest.raises(ChatRefused) as refused:
            press(rig, key, name)
        assert refused.value.code == code
    assert rig.manager.written == []


def test_the_key_is_bound_to_the_session_named_not_the_pages_pane(rig: Any) -> None:
    press(rig, "ses_1", "UP")
    assert {session for session, _ in rig.manager.written} == {"ses_1"}


def test_the_off_switch_refuses_first(rig: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "switch_on", lambda: False)
    with pytest.raises(ChatRefused) as refused:
        press(rig, "ses_1", "UP")
    assert refused.value.code == "chat_off" and rig.manager.written == []


def test_a_key_during_a_running_send_is_held_like_the_terminals_keys(rig: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(input_lock, "admit", lambda *_: input_lock.Admission.HELD)
    assert press(rig, "ses_1", "ESC") == {"sent": True, "held_until_send_ends": True}
    assert rig.manager.written == []


def test_the_route_maps_the_new_codes_and_every_code_has_a_sentence() -> None:
    from src.api.error_response import error_sentences

    assert routes.status_of("key_unknown") == 422 and routes.status_of("pane_dialog_open") == 409 and routes.status_of("dialog_unreadable") == 409
    for code in (keys.KEY_UNKNOWN, keys.DIALOG_OPEN, keys.DIALOG_UNREADABLE, keys.NOT_RUNNING, keys.BUDGET_HELD):
        assert code in error_sentences()


def test_the_route_hands_the_key_to_the_service() -> None:
    seen: List[Any] = []

    class Service:

        async def press_key(self, key: str, name: str) -> Any:
            seen.append((key, name))
            return {"sent": True}

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**{routes.APP_ATTR: Service()})))
    assert asyncio.run(routes.press_key(request, "ses_1", routes.KeyBody(key="UP"), SimpleNamespace())) == {"sent": True}
    assert seen == [("ses_1", "UP")]


def test_enter_into_a_budget_held_session_is_refused_and_other_keys_pass(rig: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    from src.core.budget_hold import gate as hold_gate
    from src.core.budget_hold.store import HoldStore

    store = HoldStore(tmp_path / "holds.db")
    store.set_hold("wi_1", "checkout rewrite", ["12"])
    monkeypatch.setattr(hold_gate, "STORE", store)
    monkeypatch.setattr(hold_gate, "switch_on", lambda: True)

    async def info(session_id: str = "") -> Any:
        return SimpleNamespace(session_row_id=12, activity_status="idle", startup_gate="ready")

    rig.manager.get_session_info = info
    with pytest.raises(ChatRefused) as refused:
        press(rig, "ses_1", "ENTER")
    assert refused.value.code == "budget_held" and rig.manager.written == []
    assert press(rig, "ses_1", "UP") == {"sent": True}
    store.clear_hold("wi_1")
    assert press(rig, "ses_1", "ENTER") == {"sent": True}
