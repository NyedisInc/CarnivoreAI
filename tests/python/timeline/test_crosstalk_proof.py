
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, Optional

import pytest

from src.core.crosstalk import store
from src.core.db import DatastoreUnreadableError
from src.core.crosstalk.delivery.dispatcher import envelope
from tests.python.timeline.exposure_helpers import CONV, SESSION
from tests.python.timeline.test_t5_fix_reads import _url

MESSAGE: Dict[str, Any] = {"id": "m-abc", "thread": "t-xyz", "sender_name": "docs", "sender_provider": "claude", "sender_model": "opus",
                           "receiver_key": SESSION, "text": "please check the footer", "source": "crosstalk"}


def _prompt_body(client: Any, main: Any, text: str) -> Dict[str, Any]:
    record = {"type": "user", "uuid": "u-1", "timestamp": "2026-11-01T10:00:00.000Z", "origin": {"kind": "human"}, "promptSource": "typed",
              "message": {"role": "user", "content": text}}
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_bytes(json.dumps(record).encode() + b"\n")
    events = client.get(_url("events"), params={"after": f"{CONV}:main:0:"}).json()["events"]
    prompt = next(e for e in events if e["kind"] == "prompt")
    return client.get(_url(f"events/{prompt['id']}")).json()


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(store, "get", lambda message_id: dict(MESSAGE) if message_id == MESSAGE["id"] else None)


def test_a_pasted_message_the_store_holds_is_proven_a_peers(api, stored) -> None:
    client, main = api
    answer = _prompt_body(client, main, envelope(MESSAGE))
    assert answer["crosstalk"] == {"from": "docs", "message_id": "m-abc"}


@pytest.mark.parametrize("change", [
    lambda m: {**m, "receiver_key": "another-session"},
    lambda m: {**m, "sender_name": "someone-else"},
])
def test_a_message_to_another_session_or_from_another_sender_proves_nothing(api, monkeypatch: pytest.MonkeyPatch, change: Any) -> None:
    client, main = api
    monkeypatch.setattr(store, "get", lambda message_id: change(MESSAGE))
    assert "crosstalk" not in _prompt_body(client, main, envelope(MESSAGE))


def test_words_that_look_like_an_envelope_prove_nothing(api, stored) -> None:
    client, main = api
    typed = envelope({**MESSAGE, "text": "words I typed myself"})
    assert "crosstalk" not in _prompt_body(client, main, typed)
    assert "crosstalk" not in _prompt_body(client, main, "see: " + envelope(MESSAGE))
    assert "crosstalk" not in _prompt_body(client, main, "plain words")


def _wrapped(text: str) -> str:
    return f'<pasted_content id="p1">\n{text}\n</pasted_content id="p1">\n'


def test_a_message_claude_wrapped_as_a_collapsed_paste_is_still_proven(api, stored) -> None:
    client, main = api
    answer = _prompt_body(client, main, _wrapped(envelope(MESSAGE)))
    assert answer["crosstalk"] == {"from": "docs", "message_id": "m-abc"}


def test_a_sender_name_with_a_parenthesis_is_proven_by_the_stored_name(api, monkeypatch: pytest.MonkeyPatch) -> None:
    client, main = api
    named = {**MESSAGE, "sender_name": "Agent - X (Corporate)"}
    monkeypatch.setattr(store, "get", lambda message_id: dict(named))
    answer = _prompt_body(client, main, envelope(named))
    assert answer["crosstalk"] == {"from": "Agent - X (Corporate)", "message_id": "m-abc"}


def test_a_header_naming_another_sender_than_the_store_still_proves_nothing(api, monkeypatch: pytest.MonkeyPatch) -> None:
    client, main = api
    named = {**MESSAGE, "sender_name": "Agent - X (Corporate)"}
    monkeypatch.setattr(store, "get", lambda message_id: dict(named))
    assert "crosstalk" not in _prompt_body(client, main, envelope({**named, "sender_name": "Agent - Y (Corporate)"}))


@pytest.mark.parametrize("error", [DatastoreUnreadableError("no store"), sqlite3.OperationalError("locked")])
def test_an_unreadable_store_leaves_the_owners_bubble_and_the_body_still_reads(api, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    client, main = api

    def broken(message_id: str) -> None:
        raise error

    monkeypatch.setattr(store, "get", broken)
    answer = _prompt_body(client, main, envelope(MESSAGE))
    assert answer["body"] and "crosstalk" not in answer
