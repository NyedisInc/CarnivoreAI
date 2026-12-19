
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from src.core import listing_attention

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)
LIVE_ARGS = dict(tmux_name="cloude_a", epoch=7, index=None, family="claude", liveness="live",
                 working_dir="/w", socket="cloude", restart_floor=lambda: None)


def test_an_observation_wins_and_its_light_rides_with_it(monkeypatch):
    verdict = SimpleNamespace(activity_hint="reading", activity_state="x")
    observation = SimpleNamespace(verdict=verdict, evidence=SimpleNamespace(registry=None), light_verdict=None)
    monkeypatch.setattr(listing_attention, "to_display", lambda v, unread, tmux_status: f"shown:{unread}:{tmux_status}")
    monkeypatch.setattr(listing_attention, "status_source_for", lambda v: "transcript")
    monkeypatch.setattr(listing_attention, "resolve_row_status_live",
                        lambda **_: (_ for _ in ()).throw(AssertionError("a row with an observation reads nothing live")))
    out = listing_attention.row_status_for_listing(observation, unread=True, tmux_status="running", now=NOW, **LIVE_ARGS)
    assert out == ("shown:True:running", "transcript", "reading", None)


def test_no_observation_reads_the_row_live_and_holds_no_light(monkeypatch):
    seen = {}
    monkeypatch.setattr(listing_attention, "resolve_row_status_live",
                        lambda **kw: seen.update(kw) or ("working", "registry", None))
    out = listing_attention.row_status_for_listing(None, unread=False, tmux_status="running", now=NOW, **LIVE_ARGS)
    assert out == ("working", "registry", None, None)
    assert seen["tmux_name"] == "cloude_a" and seen["unread"] is False and seen["tmux_status"] == "running"
