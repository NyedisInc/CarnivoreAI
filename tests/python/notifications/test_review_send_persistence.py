
from __future__ import annotations

from datetime import datetime, timezone

from src.core.notifications.contracts import NotifyEvent
from src.core.notifications.engine import COOLDOWN_EXEMPT, NotifyEngine
from src.core.notifications.presence import PresenceLeases
from src.core.notifications.routing_view import DestinationView, RoutingView
from src.core.toast_auto_ack import resolve_auto_acks
from src.models.notifications import Toast


def test_resolve_auto_acks_exempts_agent_review_deliverables() -> None:
    now = datetime.now(timezone.utc)
    review_toast = Toast(
        id="t-review",
        session_id="ses_game",
        kind="Notification",
        notify_type="agent.review",
        title="for your review",
        body="Altar and Sky.pdf",
        created_at=now,
    )
    normal_toast = Toast(
        id="t-normal",
        session_id="ses_game",
        kind="Notification",
        notify_type="session.waiting",
        title="waiting",
        body="ready",
        created_at=now,
    )
    for event_kind in ("Stop", "UserPromptSubmit", "PreToolUse"):
        acked = resolve_auto_acks([review_toast, normal_toast], event_kind)
        assert "t-review" not in acked
        if event_kind in ("Stop", "UserPromptSubmit"):
            assert "t-normal" in acked


def test_notify_engine_exempts_agent_review_from_cooldown_and_watched_drop() -> None:
    assert "agent.review" in COOLDOWN_EXEMPT

    queued: list[str] = []
    now = [1000.0]
    screens = PresenceLeases()
    assert screens.beacon("client-1", True, "ses_game") is True
    assert screens.is_watched("ses_game") is True

    engine = NotifyEngine(
        sender_lookup=lambda _k: None,
        is_muted=lambda _sid: False,
        secrets_lookup=lambda _id: None,
        clock=lambda: now[0],
        screens=screens,
    )
    engine._queue = lambda _dest, event: queued.append(event.toast_id)  # type: ignore[method-assign]

    dest = DestinationView(
        id="apns-1",
        kind="apns",
        name="iPhone",
        enabled=True,
        scope="global",
        config={},
    )

    class _View:
        revision = 1
        paused = False

        def destinations(self):
            return (dest,)

        def is_ticked(self, _col: str, type_id: str) -> bool:
            return type_id == "agent.review"

    view = _View()

    ev1 = NotifyEvent(type_id="agent.review", kind="Notification", title="for your review", ts=now[0], session_id="ses_game", toast_id="rev-1", details="PDF")
    ev2 = NotifyEvent(type_id="agent.review", kind="Notification", title="for your review", ts=now[0] + 2.0, session_id="ses_game", toast_id="rev-2", details="Gallery")

    assert engine._consider(view, dest, ev1) is True
    now[0] += 2.0
    assert engine._consider(view, dest, ev2) is True
    assert queued == ["rev-1", "rev-2"]
