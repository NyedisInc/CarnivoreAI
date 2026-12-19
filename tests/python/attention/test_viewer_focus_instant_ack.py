
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from src.core import session_view_clears
from src.core.approvals import response_questions
from src.core.attention import viewer_focus
from src.core.attention.evidence import STATE_BUSY, STATE_DONE_IDLE, AttentionVerdict
from src.core.event_hub import EventHub
from src.core.unread_store import UnreadStore


def _make_manager(tmp_path: Path, state: str = STATE_DONE_IDLE) -> SimpleNamespace:
    store = UnreadStore(tmp_path / "unread.json")
    backend = SimpleNamespace(tmux_session="cloude_demo", is_remote=False)
    registry = SimpleNamespace(get_backend=lambda sid: backend if sid == "ses_1" else None, backends={"ses_1": backend})
    obs = SimpleNamespace(verdict=AttentionVerdict(state=state, reason="turn_ended", tier="transcript"))
    watcher = SimpleNamespace(observation_for=lambda sid, now=None: obs if sid == "ses_1" else None)

    mgr = SimpleNamespace(
        _unread_store=store,
        _unread_rows={},
        _registry=registry,
        _attention_watcher=watcher,
        _instance_epochs={"ses_1": 100},
        _unread_epoch=lambda name: 100 if name == "cloude_demo" else None,
        _is_unread=lambda name, epoch=None, row_id=None: store.is_unread(name, epoch, row_id=row_id),
    )
    mgr.mark_session_viewed = lambda sid: session_view_clears.clear_on_view(mgr, session_id=sid)
    return mgr


class _CaptureHub(EventHub):
    def __init__(self) -> None:
        super().__init__()
        self.published: list[dict] = []

    @property
    def client_count(self) -> int:
        return 1

    def publish(self, frame: dict, **kwargs) -> int:  # type: ignore[override]
        self.published.append(frame)
        return 1


def _make_app_state(mgr: SimpleNamespace) -> tuple[SimpleNamespace, list[dict], MagicMock]:
    hub = _CaptureHub()
    publisher = MagicMock()
    app_state = SimpleNamespace(
        event_hub=hub,
        listing_publisher=publisher,
        services=SimpleNamespace(registry=mgr._registry),
    )
    return app_state, hub.published, publisher


def test_report_focus_publishes_status_and_wakes_listing_when_unread_clears(tmp_path: Path) -> None:
    mgr = _make_manager(tmp_path, STATE_DONE_IDLE)
    mgr._unread_store.set_flag("cloude_demo", "auto", True, epoch=100)
    app_state, published, publisher = _make_app_state(mgr)

    viewer_focus.report_focus(mgr, "ses_1", "ws1", True, marks_viewed=True, app_state=app_state)

    assert not mgr._unread_store.is_unread("cloude_demo", 100)
    assert len(published) == 1
    assert published[0]["type"] == "session.status"
    assert published[0]["session_id"] == "ses_1"
    assert published[0]["activity_status"] == "idle"
    assert published[0]["unread"] is False
    publisher.wake.assert_called_once()


def test_report_focus_does_not_publish_when_already_read_or_unfocused_or_observer(tmp_path: Path) -> None:
    mgr = _make_manager(tmp_path, STATE_DONE_IDLE)
    app_state, published, publisher = _make_app_state(mgr)

    viewer_focus.report_focus(mgr, "ses_1", "ws1", True, marks_viewed=True, app_state=app_state)
    assert published == []
    publisher.wake.assert_not_called()

    mgr._unread_store.set_flag("cloude_demo", "auto", True, epoch=100)
    viewer_focus.report_focus(mgr, "ses_1", "ws1", False, marks_viewed=True, app_state=app_state)
    viewer_focus.report_focus(mgr, "ses_1", "ws2", True, marks_viewed=False, app_state=app_state)
    assert mgr._unread_store.is_unread("cloude_demo", 100)
    assert published == []
    publisher.wake.assert_not_called()


def test_report_focus_does_not_publish_while_busy_and_preserves_response_question(tmp_path: Path, monkeypatch) -> None:
    mgr = _make_manager(tmp_path, STATE_BUSY)
    mgr._unread_store.set_flag("cloude_demo", "auto", True, epoch=100)
    app_state, published, publisher = _make_app_state(mgr)

    viewer_focus.report_focus(mgr, "ses_1", "ws1", True, marks_viewed=True, app_state=app_state)
    assert mgr._unread_store.is_unread("cloude_demo", 100)
    assert published == []
    publisher.wake.assert_not_called()

    mgr_idle = _make_manager(tmp_path / "rq", STATE_DONE_IDLE)
    mgr_idle._unread_store.set_flag("cloude_demo", "auto", True, epoch=100)
    app_state2, published2, publisher2 = _make_app_state(mgr_idle)
    monkeypatch.setattr(response_questions.get_store(), "is_waiting", lambda sid: sid == "ses_1")

    viewer_focus.report_focus(mgr_idle, "ses_1", "ws1", True, marks_viewed=True, app_state=app_state2)
    assert not mgr_idle._unread_store.is_unread("cloude_demo", 100)
    assert len(published2) == 1
    assert published2[0]["unread"] is False
    assert "activity_status" not in published2[0]
    publisher2.wake.assert_called_once()
