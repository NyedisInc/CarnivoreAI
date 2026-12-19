
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core.session_chat import live, states
from src.core.session_chat.ports import ChatRefused
from src.core.session_delivery import port
from src.core.timeline import gate
from src.plugins.sdk import conversation_events
from src.plugins.sessionchat import routes
from tests.python.session_chat.chat_helpers import SESSION
from tests.python.session_chat.test_service import Rig


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gate, "switch_on", lambda: True)
    built = Rig(tmp_path)
    yield built
    if built.service._unsubscribe is not None:
        built.service._unsubscribe()
    conversation_events.reset()


def test_a_conversation_change_frees_a_message_held_on_the_pane_and_asks_the_same_checks(rig: Rig) -> None:
    woken: List[str] = []
    rig.service.outbox.wake = woken.append  # type: ignore[method-assign]
    rig.host.adapter.plan = [port.DeliveryRefused("tmux", "pane_not_an_agent", "not claude yet", "ses_1")]

    async def go() -> None:
        await rig.service.start()
        row = await rig.service.send(SESSION, "after the clear")
        await rig.service.drain(SESSION)
        assert rig.row(row["id"])["state"] == states.QUEUED and rig.row(row["id"])["reason"] == "pane_not_an_agent"
        woken.clear()
        rig.service.kick(SESSION, edge=False)
        await asyncio.sleep(0.05)
        assert woken == []
        conversation_events.publish_changed(SESSION)
        await asyncio.sleep(0.05)
        assert woken == [SESSION], "the stored conversation caught up and nothing asked again"
    rig.run(go)
    assert rig.host.adapter.sent == ["after the clear"], "a wake only asks: the paste itself happens in the drain, once (the test drains by hand)"


def test_a_conversation_change_of_a_session_with_no_waiting_rows_asks_nothing(rig: Rig) -> None:
    woken: List[str] = []
    rig.service.outbox.wake = woken.append  # type: ignore[method-assign]

    async def go() -> None:
        await rig.service.start()
        conversation_events.publish_changed("someone-else")
        await asyncio.sleep(0.05)
    rig.run(go)
    assert woken == [] and "someone-else" not in rig.service.active


def test_the_route_answers_503_for_a_session_that_is_still_starting() -> None:
    assert routes.status_of("session_starting") == 503


def test_a_live_id_unknown_before_the_boot_readopt_ends_is_starting_not_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.bookmarks.errors import SessionNotFound

    async def missing(*_: Any, **__: Any) -> Any:
        raise SessionNotFound("no session with that id")
    monkeypatch.setattr(live.resolve, "resolve", missing)
    for finished, code in ((False, live.STARTING), (True, live.NOT_FOUND)):
        manager = SimpleNamespace(boot_readopt_finished=finished)
        host = live.LiveHost(SimpleNamespace(state=SimpleNamespace(session_manager=manager)))
        with pytest.raises(ChatRefused) as raised:
            asyncio.run(host.resolve("ses_after_restart"))
        assert raised.value.code == code


def test_the_new_code_and_the_clear_hold_have_plain_catalog_sentences() -> None:
    from src.api.error_response import error_sentences

    assert "session_starting" in error_sentences()
    catalog = (Path(__file__).resolve().parents[3] / "client" / "js" / "i18n" / "catalog.en.js").read_text(encoding="utf-8")
    assert "'session_chat.reason.pane_not_an_agent': 'waiting for claude: a new conversation has just started" in catalog
