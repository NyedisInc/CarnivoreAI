
from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from src.core.app_alerts import service, wiring as alert_wiring
from src.core.app_alerts import conditions
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.notifications import contracts
from src.core.notifications.sources import alerts as alert_source
from src.core.screens.alert import raise_new_screen_alert


@pytest.mark.asyncio
async def test_the_alert_raised_from_a_worker_thread_publishes_and_notifies_on_the_loop_thread(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    loop, loop_thread = asyncio.get_running_loop(), threading.get_ident()
    published, emitted, worker = [], [], {}
    monkeypatch.setattr(conditions, "start_runner", lambda: None)
    monkeypatch.setattr(conditions, "stop_runner", lambda: None)
    monkeypatch.setattr(alert_wiring.session_change_notice, "publish",
                        lambda app_state, frame: published.append((threading.get_ident(), frame)))
    monkeypatch.setattr(contracts, "emit", lambda event: emitted.append((threading.get_ident(), event)))
    alert_wiring.install(SimpleNamespace(), loop, db_path_for(state))
    alert_source.install(loop)

    def work() -> None:
        worker["id"] = threading.get_ident()
        raise_new_screen_alert("ab12cd34ef56ab12", "waiting_no_dialog", "claude")

    try:
        await loop.run_in_executor(None, work)
        await asyncio.sleep(0.05)
    finally:
        alert_wiring.uninstall()
    assert worker["id"] != loop_thread
    assert [t for t, _ in published] == [loop_thread] and published[0][1]["key"] == "screens.new.ab12cd34ef56ab12"
    assert [t for t, _ in emitted] == [loop_thread]
