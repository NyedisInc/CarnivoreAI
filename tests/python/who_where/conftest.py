
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, Iterator, Optional

import pytest

from src.core.owner_identity import identity, names
from src.core.terminal_viewers.tracker import TRACKER

FAKE_ADDRESS = "203.0.113.9"

MAC_CHROME = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
IPHONE_SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"


class FakeSocket:

    def __init__(self, query_params: Dict[str, str], headers: Dict[str, str], scope: Dict[str, Any]) -> None:
        self.query_params, self.headers, self.scope = query_params, headers, scope
        self.client = SimpleNamespace(host=FAKE_ADDRESS, port=5)


def fake_socket(device_id: Optional[str], client_id: str, user_agent: str, **scope: Any) -> FakeSocket:
    query: Dict[str, str] = {"client_id": client_id}
    if device_id:
        query["device_id"] = device_id
    return FakeSocket(query, {"user-agent": user_agent}, dict(scope))


@pytest.fixture()
def owner(monkeypatch) -> Iterator[Dict[str, Any]]:
    values: Dict[str, Any] = {}
    monkeypatch.setattr(identity, "os_account_full_name", lambda uid=None: None)
    names.install(lambda: {"values": dict(values)})
    yield values
    names.uninstall()


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    for session in TRACKER.sessions():
        TRACKER.forget(session)
    yield
    for session in TRACKER.sessions():
        TRACKER.forget(session)
