
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, List, Optional

import pytest

from src.core.stuck import constants as C
from src.core.stuck.announced_store import AnnouncedStore
from src.core.stuck.model import StuckItem
from src.core.stuck.notice import make_stuck_notice_raiser

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def store_at(path: Path, now: Callable[[], datetime] = lambda: NOW) -> AnnouncedStore:
    return AnnouncedStore(path, spawn=lambda work: work(), now=now)


def test_a_remembered_key_is_known_to_a_new_process(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    store_at(path).remember("u1", {"k1", "k2"}, NOW)
    assert store_at(path).keys_for("u1") == {"k1", "k2"}
    assert store_at(path).keys_for("u2") == set()


def test_forget_removes_only_those_keys(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    store = store_at(path)
    store.remember("u1", {"k1", "k2"}, NOW)
    store.forget("u1", {"k1"})
    assert store_at(path).keys_for("u1") == {"k2"}


def test_a_key_older_than_the_marks_retention_is_not_known(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    store_at(path).remember("u1", {"old"}, NOW - timedelta(days=C.EXPECTED_RETENTION_DAYS + 1))
    assert store_at(path).keys_for("u1") == set()


def test_the_store_is_bounded_per_session_and_overall(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    store = store_at(path)
    store.remember("u1", {"k%03d" % n for n in range(C.EXPECTED_MAX_PER_SESSION + 30)}, NOW)
    assert len(store_at(path).keys_for("u1") or ()) == C.EXPECTED_MAX_PER_SESSION
    for n in range(C.EXPECTED_MAX_ENTRIES // C.EXPECTED_MAX_PER_SESSION + 2):
        store.remember("s%d" % n, {"k%d" % i for i in range(C.EXPECTED_MAX_PER_SESSION)}, NOW + timedelta(minutes=n))
    total = sum(len(store_at(path).keys_for(u) or ()) for u in ["u1"] + ["s%d" % n for n in range(12)])
    assert total <= C.EXPECTED_MAX_ENTRIES


def test_sessions_whose_row_is_gone_are_dropped(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    store = store_at(path)
    store.remember("u1", {"a"}, NOW)
    store.remember("u2", {"b"}, NOW)
    store.prune_missing({"u2"})
    assert store_at(path).keys_for("u1") == set() and store_at(path).keys_for("u2") == {"b"}


def test_an_unreadable_file_answers_none_not_an_empty_set(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    path.write_bytes(b"this is not a database" * 50)
    assert store_at(path).keys_for("u1") is None


class _Manager:
    def __init__(self) -> None:
        self._notification_policy_store = object()
        self.toasts: List[Any] = []

    def notification_policy_stamp(self, session_id: str) -> Any:
        return SimpleNamespace(suppresses=False)

    def record_toast(self, **kw: Any) -> Any:
        self.toasts.append(kw)
        return SimpleNamespace(id="t%d" % len(self.toasts), model_dump=lambda: {})


def item(ident: str) -> StuckItem:
    return StuckItem(C.KIND_LONG_SHELL, NOW, "make build", (7,), ident, "make " + ident, "cmd:" + ident)


def obs(items: Any) -> Any:
    return SimpleNamespace(evidence=SimpleNamespace(stuck=items))


def raiser_for(manager: _Manager, store: AnnouncedStore, **kw: Any) -> Callable[[Any, Any], None]:
    return make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: True, announced=store, uuid_of=lambda sid: "u-" + sid, **kw)


def test_an_item_announced_before_a_restart_is_not_announced_again(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    target = SimpleNamespace(session_id="ses_1")
    before = _Manager()
    run1 = raiser_for(before, store_at(path))
    run1(target, obs(()))
    run1(target, obs((item("a"),)))
    assert len(before.toasts) == 1
    after = _Manager()
    run2 = raiser_for(after, store_at(path))
    run2(target, obs(()))
    run2(target, obs((item("a"),)))
    assert after.toasts == []


def test_an_item_that_ended_is_forgotten_so_a_later_one_toasts(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    target = SimpleNamespace(session_id="ses_1")
    manager = _Manager()
    run = raiser_for(manager, store_at(path))
    run(target, obs(()))
    run(target, obs((item("a"),)))
    run(target, obs(()))
    assert store_at(path).keys_for("u-ses_1") == set()
    restarted = raiser_for(manager, store_at(path))
    restarted(target, obs(()))
    restarted(target, obs((item("a"),)))
    assert len(manager.toasts) == 2


def test_a_key_left_over_from_a_run_where_the_item_ended_while_the_app_was_down_is_cleared(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    store_at(path).remember("u-ses_1", {item("a").key}, NOW)
    manager, clock = _Manager(), {"t": 0.0}
    run = raiser_for(manager, store_at(path), clock=lambda: clock["t"])
    run(SimpleNamespace(session_id="ses_1"), obs(()))
    assert store_at(path).keys_for("u-ses_1") == {item("a").key}
    clock["t"] = C.ANNOUNCED_STARTUP_GRACE_SECONDS + 1
    run(SimpleNamespace(session_id="ses_1"), obs(()))
    assert store_at(path).keys_for("u-ses_1") == set()


def test_with_alerts_off_the_items_are_still_remembered_so_turning_on_after_a_restart_does_not_dump(tmp_path: Path) -> None:
    path = tmp_path / "stuck_expected.db"
    target = SimpleNamespace(session_id="ses_1")
    off = _Manager()
    run = make_stuck_notice_raiser(off, None, lambda *_a: None, alerts_on=lambda: False, announced=store_at(path), uuid_of=lambda sid: "u")
    run(target, obs(()))
    run(target, obs((item("a"),)))
    assert off.toasts == [] and store_at(path).keys_for("u") == {item("a").key}


@pytest.mark.parametrize("kind,threshold", [(C.KIND_FROZEN_PANE, C.FROZEN_PANE), (C.KIND_CODEX_SILENT, C.CODEX_SILENT)])
def test_a_key_is_kept_until_a_kind_that_needs_its_whole_clock_again_can_be_listed(tmp_path: Path, kind: str, threshold: timedelta) -> None:
    path = tmp_path / "stuck_expected.db"
    again = StuckItem(kind, NOW, "pane", (), "i-" + kind, "again", "k:" + kind)
    store_at(path).remember("u-ses_1", {again.key}, NOW)
    manager, clock = _Manager(), {"t": 0.0}
    run = raiser_for(manager, store_at(path), clock=lambda: clock["t"])
    target = SimpleNamespace(session_id="ses_1")
    while clock["t"] < threshold.total_seconds() + 30:
        run(target, obs(()))
        clock["t"] += 60.0
    assert store_at(path).keys_for("u-ses_1") == {again.key}
    run(target, obs((again,)))
    assert manager.toasts == []


def test_the_startup_grace_is_derived_from_the_longest_threshold_that_restarts_with_the_app() -> None:
    longest = max(C.FROZEN_PANE, C.CODEX_SILENT).total_seconds()
    assert C.ANNOUNCED_STARTUP_GRACE_SECONDS > longest
    assert C.ANNOUNCED_STARTUP_GRACE_SECONDS == longest + C.ANNOUNCED_GRACE_MARGIN_SECONDS


def _events(logs: List[dict], name: str) -> List[dict]:
    return [e for e in logs if e["event"] == name]


def test_a_file_that_cannot_be_written_is_logged_once_not_once_per_pass(tmp_path: Path) -> None:
    from structlog.testing import capture_logs

    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    store = store_at(blocker / "stuck_expected.db")
    with capture_logs() as logs:
        for n in range(5):
            store.remember("u1", {"k%d" % n}, NOW + timedelta(minutes=n))
    assert len(_events(logs, "stuck_announced_write_failed")) == 1


def test_a_write_that_works_again_makes_the_next_failure_news(tmp_path: Path) -> None:
    from structlog.testing import capture_logs

    blocker = tmp_path / "gate"
    blocker.write_text("x")
    paths = {"now": blocker / "stuck_expected.db"}
    store = AnnouncedStore(lambda: paths["now"], spawn=lambda work: work(), now=lambda: NOW)
    with capture_logs() as logs:
        store.remember("u1", {"a"}, NOW)
        store.remember("u1", {"b"}, NOW)
        paths["now"] = tmp_path / "ok" / "stuck_expected.db"
        store.remember("u1", {"c"}, NOW)
        paths["now"] = blocker / "stuck_expected.db"
        store.remember("u1", {"d"}, NOW)
    assert len(_events(logs, "stuck_announced_write_failed")) == 2


def test_an_unreadable_file_is_logged_once_across_retries(tmp_path: Path) -> None:
    from structlog.testing import capture_logs

    path = tmp_path / "stuck_expected.db"
    path.write_bytes(b"this is not a database" * 50)
    clock = {"t": 0.0}
    store = AnnouncedStore(path, spawn=lambda work: work(), clock=lambda: clock["t"])
    with capture_logs() as logs:
        for _ in range(4):
            assert store.keys_for("u1") is None
            clock["t"] += C.EXPECTED_RETRY_SECONDS + 1
    assert len(_events(logs, "stuck_announced_unreadable")) == 1


def test_a_session_over_its_cap_does_not_rewrite_the_file_every_pass(tmp_path: Path) -> None:
    spawns: List[int] = []
    store = AnnouncedStore(tmp_path / "stuck_expected.db", spawn=lambda work: (spawns.append(1), work()), now=lambda: NOW)
    keys = {"k%03d" % n for n in range(C.EXPECTED_MAX_PER_SESSION + 10)}
    store.remember("u1", keys, NOW)
    first = spawns.copy()
    for minute in range(1, 6):
        store.remember("u1", keys, NOW + timedelta(minutes=minute))
    assert spawns == first and len(store.keys_for("u1") or ()) == C.EXPECTED_MAX_PER_SESSION


def test_keys_past_the_retention_do_not_fill_the_session_cap(tmp_path: Path) -> None:
    store = store_at(tmp_path / "stuck_expected.db")
    stale = NOW - timedelta(days=C.EXPECTED_RETENTION_DAYS + 1)
    store.remember("u1", {"old%03d" % n for n in range(C.EXPECTED_MAX_PER_SESSION)}, stale)
    store.remember("u1", {"fresh"}, NOW)
    assert store.keys_for("u1") == {"fresh"}


def _sqlite_failure(name: str) -> Exception:
    failure = __import__("sqlite3").OperationalError("text that could carry /a/private/path")
    failure.sqlite_errorname = name  # type: ignore[attr-defined]
    return failure


def test_a_different_failure_of_the_same_type_is_news_and_its_log_carries_no_free_text(tmp_path: Path) -> None:
    import errno
    from structlog.testing import capture_logs

    store = store_at(tmp_path / "stuck_expected.db")
    failures = iter([_sqlite_failure("SQLITE_BUSY"), _sqlite_failure("SQLITE_BUSY"), _sqlite_failure("SQLITE_FULL"),
                     OSError(errno.ENOSPC, "no space"), OSError(errno.EACCES, "denied /a/private/path")])

    def broken(_batch: list) -> None:
        raise next(failures)

    store._write = broken  # type: ignore[method-assign]
    with capture_logs() as logs:
        for n in range(5):
            store.remember("u1", {"k%d" % n}, NOW)
    told = _events(logs, "stuck_announced_write_failed")
    assert [e["error_code"] for e in told] == ["SQLITE_BUSY", "SQLITE_FULL", "ENOSPC", "EACCES"]
    assert "private" not in str(told)
