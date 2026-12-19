from __future__ import annotations

import asyncio
from pathlib import Path
from typing import List

import pytest

from src.core.app_alerts import service
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.sessions import guarded_paste, unsent_alert
from tests.python.session_delivery.test_gate_to_paste_wiring import (  # noqa: F401
    BODY, TYPED, GatedPane, _info, _send, _wrappers)

PROFILE = "claude-skip-permissions"


def _reset_memory() -> None:
    unsent_alert._standing.clear()
    unsent_alert._asked.clear()
    for task in list(unsent_alert._rechecks.values()):
        task.cancel()
    unsent_alert._rechecks.clear()


@pytest.fixture()
def alerts(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    db = db_path_for(state)
    service.configure(db, None)
    _reset_memory()

    def open_rows() -> List[dict]:
        return [a for a in service.list_view(db, include_closed=False, limit=50)["alerts"] if a["key"].startswith(unsent_alert.KEY_PREFIX)]

    yield open_rows
    service.configure(None, None)
    _reset_memory()


def test_a_stopped_send_raises_one_alert_naming_the_session(alerts):
    pane = GatedPane(typing=TYPED)
    info = _info(PROFILE, "claude", "wrapper")
    info.label = "api work"
    assert _send(pane, info) == guarded_paste.RETURNED_TO_BOX
    rows = alerts()
    assert len(rows) == 1 and rows[0]["title_key"] == unsent_alert.TITLE_KEY and rows[0]["params"] == {"session": "api work"}


def test_a_second_stop_and_held_messages_do_not_raise_a_second_alert(alerts):
    pane = GatedPane(typing=TYPED)
    info = _info(PROFILE, "claude", "wrapper")
    assert _send(pane, info) == guarded_paste.RETURNED_TO_BOX
    assert _send(pane, info) == guarded_paste.INPUT_BOX_BUSY
    assert _send(pane, info) == guarded_paste.INPUT_BOX_BUSY
    assert len(alerts()) == 1


def test_the_alert_clears_when_a_later_message_goes_through(alerts):
    pane = GatedPane(typing=TYPED)
    info = _info(PROFILE, "claude", "wrapper")
    assert _send(pane, info) == guarded_paste.RETURNED_TO_BOX
    pane.box, pane.typing = "", []
    assert _send(pane, info) is None
    assert alerts() == []


def test_a_clean_send_with_no_alert_asks_the_alert_center_once_per_session(alerts, monkeypatch):
    asked: list = []
    real = service.resolve_checked
    monkeypatch.setattr(service, "resolve_checked", lambda *a, **k: asked.append(a) or real(*a, **k))
    assert asyncio.run(unsent_alert.clear("cloude_probe")) is False
    assert asyncio.run(unsent_alert.clear("cloude_probe")) is False
    assert len(asked) == 1
