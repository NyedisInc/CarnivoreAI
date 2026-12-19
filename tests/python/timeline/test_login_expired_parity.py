
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from src.core.attention.transcript_records import SYNTHETIC_MODEL
from tests.python.timeline.fold_fixtures import NO_SKIP, assistant, build, differences, quiet_pad, user

LOGIN_MESSAGE = "Login reached its time limit · Please run /login"


def _lockout(second: int, **extra: Any) -> Dict[str, Any]:
    return assistant(second, [{"type": "text", "text": LOGIN_MESSAGE}], stop="stop_sequence",
                     isApiErrorMessage=True, error="authentication_failed", **extra)


def test_a_locked_out_transcript_reports_the_login_like_the_legacy_reader(tmp_path: Path) -> None:
    case = build(tmp_path, "locked", [user(1, "go"), _lockout(5)])
    got, legacy = case.fold(), case.legacy()
    assert legacy.login_expired is not None and legacy.login_expired.message == LOGIN_MESSAGE
    assert got.login_expired == legacy.login_expired
    assert differences(got, legacy, NO_SKIP) == []


def test_a_later_normal_reply_clears_the_lockout_in_both_readers(tmp_path: Path) -> None:
    records = [user(1, "go"), _lockout(5), user(9, "again"), assistant(12, [{"type": "text", "text": "ok"}], stop="end_turn")]
    case = build(tmp_path, "cleared", records)
    got, legacy = case.fold(), case.legacy()
    assert legacy.login_expired is None and got.login_expired is None
    assert differences(got, legacy, NO_SKIP) == []


def test_a_sidechain_lockout_is_ignored_by_both_readers(tmp_path: Path) -> None:
    case = build(tmp_path, "side", [user(1, "go"), _lockout(5, isSidechain=True)])
    got, legacy = case.fold(), case.legacy()
    assert legacy.login_expired is None and got.login_expired is None
    assert differences(got, legacy, NO_SKIP) == []


def test_a_sidechain_reply_after_a_lockout_does_not_clear_it(tmp_path: Path) -> None:
    side = assistant(9, [{"type": "text", "text": "ok"}], stop="end_turn", isSidechain=True)
    case = build(tmp_path, "sidecleared", [user(1, "go"), _lockout(5), side])
    got, legacy = case.fold(), case.legacy()
    assert legacy.login_expired is not None and got.login_expired == legacy.login_expired
    assert differences(got, legacy, NO_SKIP) == []


def test_a_resume_placeholder_after_a_lockout_does_not_clear_it(tmp_path: Path) -> None:
    placeholder = assistant(9, [{"type": "text", "text": "No response requested."}], stop="stop_sequence")
    placeholder["message"]["model"] = SYNTHETIC_MODEL
    case = build(tmp_path, "placeholder", [user(1, "go"), _lockout(5), placeholder])
    got, legacy = case.fold(), case.legacy()
    assert legacy.login_expired is not None and got.login_expired == legacy.login_expired
    assert differences(got, legacy, NO_SKIP) == []


def test_a_lockout_beyond_the_window_is_not_reported_by_either_reader(tmp_path: Path) -> None:
    records = [user(1, "go"), _lockout(2)] + [quiet_pad(10 + i) for i in range(60)]
    case = build(tmp_path, "far", records)
    got, legacy = case.fold(tail=4096, wide=8192), case.legacy(tail=4096, wide=8192)
    assert legacy.login_expired is None and got.login_expired is None
    assert differences(got, legacy, NO_SKIP) == []
