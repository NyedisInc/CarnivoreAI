from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from src.core.crosstalk import directory, store
from src.core.crosstalk.delivery import dispatcher as module
from src.core.crosstalk.delivery.dispatcher import Dispatcher
from src.core.mcp import protocol
from src.core.mcp.federated import LOCAL_HOST_KEY
from src.core.sessions import guarded_paste


def _drain_with(monkeypatch, code: str):
    finished, pastes = [], []
    info = SimpleNamespace(session=SimpleNamespace(id='ses_x', tmux_created_epoch=7), activity_status='idle',
                           startup_gate='ready', agent_family=None, agent_type=None, host_key=LOCAL_HOST_KEY)
    message = {'id': 'm1', 'source': 'crosstalk', 'receiver_id': 'ses_x', 'receiver_epoch': 7, 'receiver_uuid': 'u', 'receiver_key': 'u',
               'text': 'go', 'sender_name': 's', 'sender_provider': 'p', 'sender_model': None, 'thread': 't', 'reason': None,
               'created_at': time.time()}

    class Manager:
        async def get_session_info(self, session_id):
            return info

    class View:
        def __init__(self, *_):
            pass

        async def list_session_infos(self):
            return [info]

        async def list_peer_infos(self):
            return []

    async def cards(*_a, **_k):
        return [{'id': 'ses_x', 'session_uuid': 'u'}]

    async def paste(app_state, session_id, text, options=None):
        pastes.append(session_id)
        raise guarded_paste.PasteRefused(code, 'refused', session_id)

    async def no_swarm(*_a):
        return None

    claims = iter([message])
    monkeypatch.setattr(protocol, 'BatchView', View)
    monkeypatch.setattr(directory, 'list_cards', cards)
    monkeypatch.setattr(store, 'claim_for', lambda key: next(claims, None))
    monkeypatch.setattr(store, 'finish', lambda mid, status, reason=None: finished.append((status, reason)))
    monkeypatch.setattr(guarded_paste, 'paste_through_gates', paste)
    monkeypatch.setattr(module, '_record_swarm', no_swarm)
    dispatcher = Dispatcher(SimpleNamespace(state=SimpleNamespace(session_manager=Manager())))

    async def run() -> int:
        await dispatcher._drain('u')
        armed = len(dispatcher._startup_retries.get('m1', []))
        dispatcher.close()
        return armed

    return finished, asyncio.run(run()), pastes


def test_a_message_refused_for_a_draft_in_the_box_is_held_with_bounded_wakes(monkeypatch):
    finished, armed, pastes = _drain_with(monkeypatch, 'input_box_busy')
    assert finished == [('held', 'input_box_busy')] and pastes == ['ses_x']
    assert armed == 3


@pytest.mark.parametrize('code', ['returned_to_box', 'delivery_uncertain'])
def test_a_message_that_may_have_landed_is_not_held_for_a_second_paste(monkeypatch, code):
    finished, armed, pastes = _drain_with(monkeypatch, code)
    assert finished == [('failed', code)] and armed == 0 and pastes == ['ses_x']


def test_a_draft_cleared_without_sending_wakes_the_held_message_with_bounded_looks(monkeypatch):
    async def run() -> list:
        dispatcher = Dispatcher(SimpleNamespace(state=SimpleNamespace()))
        woken: list = []
        monkeypatch.setattr(dispatcher, 'wake', lambda key: woken.append(key))
        loop = asyncio.get_running_loop()
        delays: list = []
        real = loop.call_later
        mine = dispatcher._draft_retry

        def call_later(delay, fn, *args):
            if getattr(fn, '__self__', None) is mine:
                delays.append(delay)
                return real(0, fn, *args)
            return real(delay, fn, *args)

        monkeypatch.setattr(loop, 'call_later', call_later)
        message = {'id': 'm9', 'receiver_key': 'u'}
        for _ in range(5):
            dispatcher._retry_draft_held(message)
            await asyncio.sleep(0.01)
        dispatcher.close()
        return [delays, woken]

    delays, woken = asyncio.run(run())
    assert delays == list(module.DRAFT_RETRY_DELAYS) and woken == ['u'] * 4
