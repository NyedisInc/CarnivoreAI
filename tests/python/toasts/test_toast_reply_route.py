
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import session_toast_routes
from src.api.auth import require_auth
from src.core.sessions import guarded_paste


class _FakeToasts:
    def __init__(self) -> None:
        self.acked: list[tuple[str, str, str]] = []

    def ack(self, session_id: str, toast_id: str, reason: str) -> bool:
        self.acked.append((session_id, toast_id, reason))
        return True


def _build_app() -> tuple[FastAPI, _FakeToasts]:
    app = FastAPI()
    toasts = _FakeToasts()
    app.state.services = SimpleNamespace(toasts=toasts)
    app.include_router(session_toast_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: None
    return app, toasts


def test_reply_toast_delivers_and_acks(monkeypatch: pytest.MonkeyPatch) -> None:
    app, toasts = _build_app()
    pasted: list[tuple[str, str]] = []

    async def fake_paste(_state, session_id: str, text: str, _opts):
        pasted.append((session_id, text))

    monkeypatch.setattr(guarded_paste, "paste_through_gates", fake_paste)
    monkeypatch.setattr(
        session_toast_routes.connection_manager,
        "broadcast_to_session",
        AsyncMock(return_value=None),
    )

    client = TestClient(app)
    res = client.post(
        "/api/v1/toasts/toast-99/reply",
        json={"session_id": "ses_abc", "text": "  Approved — looks great!  ", "ack": True},
    )
    assert res.status_code == 200, res.text
    assert pasted == [("ses_abc", "Approved — looks great!")]
    assert len(toasts.acked) == 1
    assert toasts.acked[0][:2] == ("ses_abc", "toast-99")


def test_reply_toast_409_does_not_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    app, toasts = _build_app()

    async def fake_paste(_state, _session_id: str, _text: str, _opts):
        raise guarded_paste.PasteRefused("pane_dialog_open", "a dialog is open on the pane")

    monkeypatch.setattr(guarded_paste, "paste_through_gates", fake_paste)
    client = TestClient(app)
    res = client.post(
        "/api/v1/toasts/toast-99/reply",
        json={"session_id": "ses_abc", "text": "Ship it"},
    )
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "pane_dialog_open"
    assert toasts.acked == []


def test_reply_toast_rejects_blank_text() -> None:
    app, toasts = _build_app()
    client = TestClient(app)
    res = client.post(
        "/api/v1/toasts/toast-99/reply",
        json={"session_id": "ses_abc", "text": "   "},
    )
    assert res.status_code == 422
    assert toasts.acked == []
