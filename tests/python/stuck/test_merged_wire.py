
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import src.api.parked_work_listing as listing
from src.core.attention import light_paint
from src.core.session_status import STATUS_IDLE, STATUS_UNKNOWN, STATUS_WORKING
from src.core.stuck import constants as C, expected
from src.core.stuck.expected_store import ExpectedStore
from src.core.stuck.model import StuckItem
from src.models import Session, SessionInfo
from src.models.light_paint import LightPaint

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def _row(monkeypatch, tmp_path, *, marked: bool) -> SessionInfo:
    store = ExpectedStore(tmp_path / "e.db", spawn=lambda work: None)
    monkeypatch.setattr(expected, "_STORE", store)
    quiet = StuckItem(C.KIND_LONG_SHELL, NOW, "listener --wait", (7,), "shell:7:1", "listener --wait")
    loud = StuckItem(C.KIND_FROZEN_PANE, NOW, "busy, but the screen has not changed", (), "pane", "", "screen:abc")
    if marked:
        store.mark("u1", quiet, NOW)
    evidence = SimpleNamespace(stuck=(quiet, loud))
    monkeypatch.setattr(listing, "fresh_claude_observation", lambda w, i, n: SimpleNamespace(evidence=evidence))
    info = SessionInfo(session=Session(id="ses_1", working_dir="/w"), unread=False, activity_status=STATUS_UNKNOWN, session_uuid="u1",
                       light=LightPaint(activity_status=STATUS_WORKING, activity_hint=None, status_source="registry"))
    listing.mark_parked_work(SimpleNamespace(_attention_watcher=None), [info])
    return info


def test_the_browser_copy_has_the_held_light_and_no_expected_item_and_the_peer_copy_is_raw(monkeypatch, tmp_path):
    info = _row(monkeypatch, tmp_path, marked=True)
    sent = light_paint.for_browser([info])[0].model_dump(mode="json")
    assert sent["activity_status"] == STATUS_WORKING and "light" not in sent
    assert [i["kind"] for i in sent["stuck"]] == [C.KIND_FROZEN_PANE]
    assert sent["stuck_expected"] == 1
    peer = light_paint.for_browser([info], is_peer=True)[0].model_dump(mode="json")
    assert peer["activity_status"] == STATUS_UNKNOWN
    assert [i["kind"] for i in peer["stuck"]] == [C.KIND_FROZEN_PANE] and peer["stuck_expected"] == 1


def test_an_idle_hold_and_a_marked_command_that_stopped_still_count(monkeypatch, tmp_path):
    info = _row(monkeypatch, tmp_path, marked=True)
    monkeypatch.setattr(listing, "fresh_claude_observation", lambda w, i, n: SimpleNamespace(evidence=SimpleNamespace(stuck=())))
    info.light = LightPaint(activity_status=STATUS_IDLE, activity_hint=None, status_source="registry")
    listing.mark_parked_work(SimpleNamespace(_attention_watcher=None), [info])
    sent = light_paint.for_browser([info])[0].model_dump(mode="json")
    assert sent["activity_status"] == STATUS_IDLE and sent["stuck"] == [] and sent["stuck_expected"] == 1
