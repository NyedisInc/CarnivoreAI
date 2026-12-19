
from __future__ import annotations

import json

import pytest

from src.core.notifications.kinds import webpush
from src.core.notifications.sources import alerts as alert_source
from src.core.session_chat import alerts as chat_alerts


def _row(actions):
    return {"id": "al_1", "key": chat_alerts.key_of("cr_1"), "severity": "warn", "actions": actions,
            "params": {"session": "api work", "text": "SECRET MESSAGE TEXT"}}


def test_a_waiting_message_alert_pushes_the_chat_link_and_no_text() -> None:
    link = [{"id": "open_chat", "label_key": chat_alerts.OPEN_KEY, "href": chat_alerts.CHAT_LINK + "u-1"}]
    payload = webpush.build_payload(alert_source.event_for(_row(link)))
    assert payload["path"] == "/#chat/u-1"
    assert "SECRET" not in json.dumps(payload) and "http" not in json.dumps(payload)


@pytest.mark.parametrize("href", ["https://evil.example/x", "//evil.example", "#a b", "#a\nb", "#a\\b", "#", "#" + "a" * 400, "/session/x", "javascript:1"])
def test_an_unsafe_or_malformed_link_never_becomes_the_push_path(href: str) -> None:
    payload = webpush.build_payload(alert_source.event_for(_row([{"id": "o", "label_key": "app_alert.x", "href": href}])))
    assert payload["path"] == "/"
