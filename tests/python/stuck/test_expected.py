
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.core.stuck import constants as C
from src.core.stuck.expected import split_items
from src.core.stuck.expected_store import ExpectedStore, ExpectedStoreError
from src.core.stuck.model import StuckItem

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def shell(text="make build", kind=C.KIND_LONG_SHELL, ident="shell:7:1", since=NOW) -> StuckItem:
    return StuckItem(kind, since, "redacted " + text, (7,), ident, text)


def freeze(since=NOW) -> StuckItem:
    return StuckItem(C.KIND_FROZEN_PANE, since, "busy, but the screen has not changed", (), "frozen")


def test_a_command_keeps_its_key_when_restarted_or_when_its_kind_changes():
    first = shell("make  build", C.KIND_LEFTOVER_SHELL, "shell:7:100")
    again = shell("make build", C.KIND_LONG_SHELL, "shell:99:900", NOW + timedelta(days=3))
    assert first.key == again.key
    assert shell("make test").key != first.key
    assert shell("MAKE build").key != first.key


def test_an_item_without_a_command_covers_only_its_own_occurrence():
    assert freeze().key == freeze().key
    assert freeze(NOW + timedelta(hours=4)).key != freeze().key
    call = StuckItem(C.KIND_OPEN_TOOL_CALL, NOW, "x has not returned", (), "tool:x", "x")
    assert call.key != freeze().key
    assert StuckItem(C.KIND_OPEN_TOOL_CALL, NOW + timedelta(minutes=1), "x", (), "tool:x", "x").key != call.key
    assert all(len(i.key) == C.EXPECTED_KEY_CHARS for i in (freeze(), call))


def test_the_wire_carries_the_key_as_the_opaque_id():
    item = shell()
    assert item.to_wire()["id"] == item.key


def test_a_mark_survives_a_restart_and_belongs_to_one_session(tmp_path: Path):
    path = tmp_path / "expected.db"
    item = shell()
    ExpectedStore(path).mark("u1", item, NOW)
    reopened = ExpectedStore(path)
    assert set(reopened.marks_for("u1") or {}) == {item.key}
    assert reopened.marks_for("u2") == {}
    assert (reopened.marks_for("u1") or {})[item.key].detail == item.detail


def test_the_file_holds_the_redacted_detail_and_never_the_raw_command(tmp_path: Path):
    path = tmp_path / "expected.db"
    ExpectedStore(path).mark("u1", StuckItem(C.KIND_LONG_SHELL, NOW, "a redacted line", (1,), "s", "RAW-COMMAND-TEXT --token abc"), NOW)
    assert b"RAW-COMMAND-TEXT" not in path.read_bytes()
    columns = [r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(stuck_expected)")]
    assert "match_text" not in columns


def test_marking_twice_and_undoing_twice_change_nothing_more(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db")
    item = shell()
    store.mark("u1", item, NOW)
    store.mark("u1", item, NOW + timedelta(minutes=1))
    assert len(store.marks_for("u1") or {}) == 1
    assert store.unmark("u1", item.key) is True
    assert store.unmark("u1", item.key) is False
    assert store.marks_for("u1") == {}


def test_the_store_stays_bounded_and_forgets_old_marks(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(C, "EXPECTED_MAX_PER_SESSION", 3)
    monkeypatch.setattr(C, "EXPECTED_MAX_ENTRIES", 5)
    store = ExpectedStore(tmp_path / "e.db")
    for n in range(6):
        store.mark("u1", shell("job %d" % n), NOW + timedelta(minutes=n))
    assert len(store.marks_for("u1") or {}) == 3
    assert shell("job 5").key in (store.marks_for("u1") or {})
    for n in range(4):
        store.mark("u2", shell("other %d" % n), NOW + timedelta(hours=1, minutes=n))
    total = sum(len(store.marks_for(u) or {}) for u in ("u1", "u2"))
    assert total <= 5
    old = ExpectedStore(tmp_path / "old.db")
    old.mark("u1", shell("ancient"), NOW - timedelta(days=C.EXPECTED_RETENTION_DAYS + 1))
    assert old.marks_for("u1") == {}


def test_a_mark_a_live_item_keeps_matching_is_refreshed_at_most_daily(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db")
    item = shell()
    store.mark("u1", item, NOW)
    store.touch("u1", [item.key], NOW + timedelta(hours=1))
    assert (store.marks_for("u1") or {})[item.key].last_matched_at == NOW
    store.touch("u1", [item.key], NOW + timedelta(days=2))
    assert (store.marks_for("u1") or {})[item.key].last_matched_at == NOW + timedelta(days=2)


def test_marks_of_a_session_whose_row_is_gone_are_dropped(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db")
    store.mark("alive", shell("a"), NOW)
    store.mark("gone", shell("b"), NOW)
    assert store.prune_missing({"alive"}) == 1
    assert store.marks_for("gone") == {} and len(store.marks_for("alive") or {}) == 1


def test_an_unreadable_store_marks_nothing_expected_and_retries_later(tmp_path: Path):
    path = tmp_path / "e.db"
    path.mkdir()
    clock = [0.0]
    store = ExpectedStore(path, clock=lambda: clock[0])
    assert store.marks_for("u1") is None
    clock[0] += 5
    assert store.marks_for("u1") is None
    split = split_items("u1", [shell()], store=store)
    assert [i.kind for i in split.active] == [C.KIND_LONG_SHELL] and split.expected == () and split.readable is False
    path.rmdir()
    clock[0] += C.EXPECTED_RETRY_SECONDS
    assert store.marks_for("u1") == {}


def test_a_failed_write_is_an_error_not_a_silent_success(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(ExpectedStoreError):
        ExpectedStore(blocker / "e.db").mark("u1", shell(), NOW)


def test_split_moves_marked_items_out_of_the_row_and_leaves_the_rest(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db")
    quiet, loud = shell("listener --wait"), shell("make build", C.KIND_SLEEP_LOOP, "shell:8:2")
    store.mark("u1", quiet, NOW)
    split = split_items("u1", [quiet, loud], store=store, at=NOW)
    assert split.active == (loud,) and split.expected == (quiet,)
    restarted = shell("listener --wait", C.KIND_LEFTOVER_SHELL, "shell:55:9")
    assert split_items("u1", [restarted], store=store, at=NOW).expected == (restarted,)
    assert split_items("u2", [quiet], store=store, at=NOW).active == (quiet,)
    assert split_items(None, [quiet], store=store).keyed is False
