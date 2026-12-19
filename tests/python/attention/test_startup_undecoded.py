
from __future__ import annotations

from datetime import datetime, timezone

import pytest
import structlog

from src.core.attention.startup_screen import StartupScreen
from src.core.attention.startup_undecoded import EVENT_NAME, UNDECODED_PASSES_BEFORE_WARNING, UndecodedStartupWatch

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
INSTANCE = ("s", "n", 1, 9)


def shown(kind: str = "dev_channels", matched: bool = True) -> StartupScreen:
    return StartupScreen(kind, "screen text that must never be logged", NOW, matched)


def pass_n(watch: UndecodedStartupWatch, n: int, **kw) -> list:
    args = {"screen": shown(), "dialog": None, "instance": INSTANCE, "session": "ses_1", **kw}
    return [watch.observe(args["session"], args["instance"], args["screen"], dialog=args["dialog"], family="claude") for _ in range(n)]


def test_warns_once_after_the_limit_and_never_logs_the_screen() -> None:
    watch = UndecodedStartupWatch()
    with structlog.testing.capture_logs() as logs:
        answers = pass_n(watch, UNDECODED_PASSES_BEFORE_WARNING + 4)
    assert answers.count(True) == 1 and answers.index(True) == UNDECODED_PASSES_BEFORE_WARNING - 1
    events = [e for e in logs if e["event"] == EVENT_NAME]
    assert len(events) == 1 and events[0]["screen_kind"] == "dev_channels" and events[0]["family"] == "claude"
    assert events[0]["session_id"] == "ses_1" and "screen text" not in str(events[0])


def test_a_decoded_dialog_or_a_fallback_or_a_read_only_kind_never_warns() -> None:
    assert not any(pass_n(UndecodedStartupWatch(), 6, dialog=object()))
    assert not any(pass_n(UndecodedStartupWatch(), 6, screen=shown("unrecognized", matched=False)))
    assert not any(pass_n(UndecodedStartupWatch(), 6, screen=shown("resume_picker")))


def test_a_new_launch_warns_again_and_a_gap_restarts_the_count() -> None:
    watch = UndecodedStartupWatch()
    assert any(pass_n(watch, 3))
    assert any(pass_n(watch, 3, instance=("s", "n", 2, 10)))
    other = UndecodedStartupWatch()
    pass_n(other, 2)
    pass_n(other, 1, screen=None)
    assert not any(pass_n(other, 2))


@pytest.mark.parametrize("count", [1, 2])
def test_below_the_limit_is_quiet(count: int) -> None:
    assert not any(pass_n(UndecodedStartupWatch(), count))
