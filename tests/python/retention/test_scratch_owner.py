
from __future__ import annotations

from pathlib import Path
from typing import FrozenSet, Optional, Set

import os

import pytest

from src.config.retention import RetentionConfig
from src.core.retention import scratch_owner as owner
from src.core.retention.paths import RetentionPaths, default_paths
from src.core.retention.scratch_book import build_book
from src.core.retention.scratch_owner import ConversationBook
from src.core.retention.service import RetentionService
from tests.python.retention.conftest import make_file

HOUR = 3600
OLD = 48 * HOUR
RUNNING, ASLEEP, OVER, STRANGER = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222",
                                   "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444")


def _paths(roots: RetentionPaths, tmp_path: Path, live: Optional[Set[str]], book: Optional[ConversationBook],
           open_now: FrozenSet[str] = frozenset()) -> RetentionPaths:
    root = tmp_path / "claude-501"
    root.mkdir(exist_ok=True)
    if book is not None and live:
        missing = {u: make_file(tmp_path / "tx" / f"{u}.jsonl", content=b"{}\n") for u in live if u not in book.transcripts}
        book = ConversationBook(book.kept, book.known, {**book.transcripts, **missing}, book.complete)
    return RetentionPaths(roots.state_dir, roots.rollback_dir, roots.menubar_log_dir, roots.drive_root, is_mount=lambda _p: True,
                          scratch_root=root, live_sessions=lambda: live, conversation_book=lambda: book,
                          open_folders=lambda _r: open_now)


def _folder(paths: RetentionPaths, conversation: str, age: float = OLD) -> Path:
    base = paths.scratch_root / "s" / owner.folder_id(conversation)
    make_file(base / "scratchpad" / "a.txt", 5, age_seconds=age)
    return base


def _book(kept: Set[str], known: Set[str], transcripts: Optional[dict] = None) -> ConversationBook:
    return ConversationBook(frozenset(kept), frozenset(known | kept), transcripts or {})


def _run(paths: RetentionPaths, dry: bool = False):
    return RetentionService(lambda: paths, RetentionConfig).run(dry_run=dry)


def test_the_folder_id_matches_the_one_claude_code_made_for_this_conversation() -> None:
    assert owner.folder_id("2c382952-a71b-4e29-a8e7-a810b142e255") == "115001442405"


def test_a_numbered_folder_of_a_running_session_is_kept_though_old(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live={RUNNING}, book=_book({RUNNING}, set()))
    base = _folder(p, RUNNING)
    report = _run(p)
    assert (base / "scratchpad" / "a.txt").exists()
    assert [a.status for a in report.actions] == ["skipped"] and "running" in report.actions[0].detail
    assert report.actions[0].bytes == 5


def test_a_resumed_running_session_keeps_the_folder_of_the_conversation_it_continued(roots, tmp_path) -> None:
    transcript = make_file(tmp_path / "t.jsonl", content=f'{{"scratchpadDirectory":"/private/tmp/claude-501/s/{owner.folder_id(OVER)}/scratchpad"}}\n'.encode())
    p = _paths(roots, tmp_path, live={RUNNING}, book=_book({RUNNING}, {OVER}, {RUNNING: transcript}))
    base = _folder(p, OVER)
    _run(p)
    assert (base / "scratchpad" / "a.txt").exists()


def test_a_numbered_folder_of_a_finished_known_session_is_cleared(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, OVER)
    report = _run(p)
    assert report.counts() == {"done": 1} and list((base / "scratchpad").iterdir()) == []


def test_an_unknown_owner_is_kept_and_counted_with_its_space(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, STRANGER)
    action = _run(p, dry=True).actions[0]
    assert (base / "scratchpad" / "a.txt").exists()
    assert action.status == "skipped" and "owner unknown" in action.detail and action.bytes == 5


def test_an_asleep_session_is_kept(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live=set(), book=_book({ASLEEP}, set()))
    base = _folder(p, ASLEEP)
    action = _run(p).actions[0]
    assert (base / "scratchpad" / "a.txt").exists() and "asleep" in action.detail


def test_an_archived_session_is_cleared(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {ASLEEP}))
    base = _folder(p, ASLEEP)
    assert _run(p).counts() == {"done": 1} and not (base / "scratchpad" / "a.txt").exists()


@pytest.mark.parametrize("live,book", [(None, _book(set(), {OVER})), (set(), None)])
def test_an_unreadable_registry_or_book_keeps_everything(roots, tmp_path, live, book) -> None:
    p = _paths(roots, tmp_path, live=live, book=book)
    base = _folder(p, OVER)
    action = _run(p).actions[0]
    assert (base / "scratchpad" / "a.txt").exists() and action.status == "skipped" and "could not be read" in action.detail


def test_an_unreadable_transcript_of_a_running_session_keeps_everything(roots, tmp_path) -> None:
    missing = tmp_path / "gone.jsonl"
    p = _paths(roots, tmp_path, live={RUNNING}, book=_book({RUNNING}, {OVER}, {RUNNING: missing}))
    base = _folder(p, OVER)
    assert "could not be read" in _run(p).actions[0].detail and (base / "scratchpad" / "a.txt").exists()


def test_a_file_open_in_the_folder_keeps_it(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}), open_now=frozenset({f"s/{owner.folder_id(OVER)}"}))
    base = _folder(p, OVER)
    assert "open" in _run(p).actions[0].detail and (base / "scratchpad" / "a.txt").exists()


def test_a_recent_change_keeps_a_finished_sessions_folder(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, OVER, age=HOUR)
    assert _run(p).actions[0].status == "skipped" and (base / "scratchpad" / "a.txt").exists()


def test_apply_rechecks_the_owner_before_deleting(roots, tmp_path) -> None:
    from src.core.retention import scratch
    from src.core.retention.errors import ProtectedPathError
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, OVER)
    action = scratch.plan(p, 24)[0]
    started = _paths(roots, tmp_path, live={OVER}, book=_book({OVER}, set()))
    with pytest.raises(ProtectedPathError):
        scratch.apply(action, started, 24)
    assert (base / "scratchpad" / "a.txt").exists()


def test_the_book_reads_rows_read_only_and_names_transcripts(tmp_path) -> None:
    import sqlite3
    db = tmp_path / "carnivore.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE sessions (claude_session_uuid TEXT, archived_at TEXT)")
    conn.executemany("INSERT INTO sessions VALUES (?, ?)", [(ASLEEP, None), (OVER, "2026-01-01"), (None, None)])
    conn.commit(); conn.close()
    proj = tmp_path / "projects" / "-p"
    make_file(proj / f"{STRANGER}.jsonl", 3)
    book = build_book(db, [tmp_path / "projects"])
    assert book is not None and book.kept == {ASLEEP} and book.known == {ASLEEP, OVER, STRANGER}
    assert build_book(tmp_path / "missing.db", []) is None and not (tmp_path / "missing.db").exists()


def test_a_server_on_another_state_dir_touches_no_real_root(tmp_path, monkeypatch) -> None:
    from src.config.platform_dirs import data_root_for_home

    monkeypatch.setenv("CARNIVORE_ROLLBACK_DIR", "/Users/someone/real-rollback")
    home = tmp_path / "home"
    real = data_root_for_home(home) / "Carnivore"
    real.mkdir(parents=True)
    other = tmp_path / "slot-state"
    other.mkdir()
    isolated = default_paths(other, home=home)
    assert isolated.scratch_root is None and isolated.drive_root.is_relative_to(other)
    assert isolated.rollback_dir.is_relative_to(other) and isolated.menubar_log_dir.is_relative_to(other)
    own = default_paths(real, home=home)
    assert own.scratch_root is not None and str(own.scratch_root).startswith("/private/tmp/claude-")
    assert str(own.rollback_dir) == "/Users/someone/real-rollback"



def _uuid_folder(paths: RetentionPaths, name: str, age: float = OLD) -> Path:
    base = paths.scratch_root / "proj" / name
    make_file(base / "scratchpad" / "a.txt", 5, age_seconds=age)
    return base


@pytest.mark.parametrize("name", ["1234567890123456", "9f2c41d07ab3", "695852260427-2"])
def test_a_folder_name_of_no_known_shape_is_kept_and_listed(roots, tmp_path, name) -> None:
    p = _paths(roots, tmp_path, live={RUNNING}, book=_book({RUNNING}, set()))
    base = _uuid_folder(p, name)
    action = _run(p).actions[0]
    assert (base / "scratchpad" / "a.txt").exists() and action.status == "skipped"
    assert "not recognized" in action.detail and action.bytes == 5


def test_a_uuid_folder_uses_the_same_owner_evidence(roots, tmp_path) -> None:
    p = _paths(roots, tmp_path, live=set(), book=_book({ASLEEP}, {OVER}))
    asleep, stranger, over = (_uuid_folder(p, n) for n in (ASLEEP, STRANGER, OVER))
    _run(p)
    assert (asleep / "scratchpad" / "a.txt").exists() and (stranger / "scratchpad" / "a.txt").exists()
    assert not (over / "scratchpad" / "a.txt").exists()


def test_a_uuid_folder_named_by_a_running_transcript_is_kept(roots, tmp_path) -> None:
    transcript = make_file(tmp_path / "t.jsonl", content=f'x /claude-501/s/{owner.folder_id(OVER)}/scratchpad\n'.encode())
    p = _paths(roots, tmp_path, live={RUNNING}, book=_book({RUNNING}, {OVER}, {RUNNING: transcript}))
    base = _folder(p, OVER)
    _run(p)
    assert (base / "scratchpad" / "a.txt").exists()


def test_a_disk_mounted_inside_the_scratchpad_keeps_the_whole_folder_and_the_walk_never_crosses(roots, tmp_path, monkeypatch) -> None:
    from src.core.retention import scratch
    from src.core.retention.errors import ProtectedPathError
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, OVER)
    mnt = make_file(base / "scratchpad" / "mnt" / "share.txt", 5, age_seconds=OLD)
    real = scratch._device

    def fake(path: Path) -> int:
        return 999 if Path(path).name == "mnt" else real(path)

    monkeypatch.setattr(scratch, "_device", fake)
    action = _run(p, dry=True).actions[0]
    assert action.status == "skipped" and "mounted" in action.detail
    with pytest.raises(ProtectedPathError):
        scratch.apply(scratch.Action(scratch.TASK, scratch.OP, base / "scratchpad", None, 5), p, 24)
    fd = scratch._open_dir(str(base / "scratchpad"), None)
    failures: list = []
    try:
        scratch._clear_dir(fd, 1, base / "scratchpad", failures)
    finally:
        os.close(fd)
    assert failures and all("another disk" in why for _p, why in failures)
    assert mnt.exists()


@pytest.mark.parametrize("answer", [None])
def test_lsof_failing_keeps_the_folder_and_is_asked_once_and_only_after_the_owner_rule(roots, tmp_path, answer) -> None:
    calls = []
    p = _paths(roots, tmp_path, live={RUNNING}, book=_book({RUNNING}, {OVER, ASLEEP}))
    p = RetentionPaths(**{**p.__dict__, "open_folders": lambda r: calls.append(r) or answer})
    _folder(p, RUNNING), _folder(p, OVER)
    other = _folder(p, ASLEEP)
    report = _run(p)
    details = sorted(a.detail for a in report.actions)
    assert len(calls) == 1 and any("open files" in d for d in details)
    assert (other / "scratchpad" / "a.txt").exists()


def test_lsof_failure_is_remembered_and_never_stalls(monkeypatch, tmp_path) -> None:
    import subprocess
    calls = []

    def boom(*a, **k):
        calls.append(a)
        raise subprocess.TimeoutExpired("lsof", 1)

    monkeypatch.setattr(owner.subprocess, "run", boom)
    owner._open_cache = (0.0, "", frozenset())
    assert owner.open_folders(tmp_path) is None and owner.open_folders(tmp_path) is None and len(calls) == 1


def test_a_session_archived_in_the_last_week_is_still_listed(tmp_path) -> None:
    import sqlite3
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    db = tmp_path / "carnivore.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE sessions (claude_session_uuid TEXT, archived_at TEXT)")
    stamp = lambda days: (now - timedelta(days=days)).isoformat()  # noqa: E731
    conn.executemany("INSERT INTO sessions VALUES (?, ?)", [(ASLEEP, stamp(2)), (OVER, stamp(30)), (STRANGER, "not a time"), (RUNNING, "")])
    conn.commit(); conn.close()
    book = build_book(db, [], now=now.timestamp())
    assert book is not None and book.kept == {ASLEEP, STRANGER, RUNNING} and OVER not in book.kept


def test_a_running_conversation_with_no_transcript_found_keeps_everything(roots, tmp_path) -> None:
    raw = _book({RUNNING}, {OVER}, {})
    p = RetentionPaths(**{**_paths(roots, tmp_path, live={RUNNING}, book=raw).__dict__, "conversation_book": lambda: raw})
    base = _folder(p, OVER)
    assert "no transcript was found" in _run(p).actions[0].detail and (base / "scratchpad" / "a.txt").exists()


def test_a_project_folder_that_cannot_be_listed_keeps_everything(roots, tmp_path, monkeypatch) -> None:
    from src.core.retention import scratch_book
    projects = tmp_path / "projects"
    (projects / "-p").mkdir(parents=True)
    real = Path.iterdir

    def deny(self):
        if self.name == "-p":
            raise PermissionError("denied")
        return real(self)

    monkeypatch.setattr(Path, "iterdir", deny)
    files, complete = scratch_book.transcript_files([projects])
    assert files == {} and complete is False


def test_the_real_state_folder_is_matched_by_samefile_and_isolation_is_logged_once(tmp_path, monkeypatch) -> None:
    from src.config.platform_dirs import data_root_for_home
    from src.core.retention import paths as paths_mod
    home = tmp_path / "home"
    real = data_root_for_home(home) / "Carnivore"
    real.mkdir(parents=True)
    link = tmp_path / "alias"
    link.symlink_to(real)
    assert default_paths(link, home=home).scratch_root is not None
    logged = []
    monkeypatch.setattr(paths_mod.logger, "warning", lambda *a, **k: logged.append(a))
    paths_mod._isolation_logged = False
    other = tmp_path / "slot"
    other.mkdir()
    default_paths(other, home=home), default_paths(other, home=home)
    assert len(logged) == 1


def test_the_real_home_comes_from_the_user_record_not_from_home_env(tmp_path, monkeypatch) -> None:
    from src.config.platform_dirs import data_root_for_home

    monkeypatch.setenv("HOME", str(tmp_path / "fake"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "fake"))
    state = data_root_for_home(tmp_path / "fake") / "Carnivore"
    state.mkdir(parents=True)
    assert default_paths(state).scratch_root is None



def test_a_folder_swapped_for_a_link_between_the_check_and_the_open_is_never_followed(roots, tmp_path, monkeypatch) -> None:
    from src.core.retention import scratch
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, OVER)
    sub = base / "scratchpad" / "sub"
    make_file(sub / "x.txt", 5, age_seconds=OLD)
    outside = tmp_path / "outside"
    precious = make_file(outside / "precious.txt", 5, age_seconds=OLD)
    action = scratch.plan(p, 24)[0]
    swapped = []

    def swap(path: Path) -> None:
        if path == sub and not swapped:
            swapped.append(path)
            for f in sub.iterdir():
                f.unlink()
            sub.rmdir()
            sub.symlink_to(outside)

    monkeypatch.setattr(scratch, "_before_open", swap)
    with pytest.raises(Exception):
        scratch.apply(action, p, 24)
    assert swapped and precious.exists()


def test_the_scratchpad_itself_swapped_for_a_link_is_never_followed(roots, tmp_path, monkeypatch) -> None:
    from src.core.retention import scratch
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, OVER)
    outside = tmp_path / "outside"
    precious = make_file(outside / "precious.txt", 5, age_seconds=OLD)
    action = scratch.plan(p, 24)[0]

    def swap(path: Path) -> None:
        if path == base / "scratchpad":
            for f in (base / "scratchpad").iterdir():
                f.unlink()
            (base / "scratchpad").rmdir()
            (base / "scratchpad").symlink_to(outside)

    monkeypatch.setattr(scratch, "_before_open", swap)
    with pytest.raises(Exception):
        scratch.apply(action, p, 24)
    assert precious.exists()


def test_a_running_session_with_no_transcript_is_named_in_the_reason_and_the_log(roots, tmp_path, monkeypatch) -> None:
    logged = []
    monkeypatch.setattr(owner.logger, "warning", lambda *a, **k: logged.append((a, k)))
    raw = _book({RUNNING}, {OVER}, {})
    p = RetentionPaths(**{**_paths(roots, tmp_path, live={RUNNING}, book=raw).__dict__, "conversation_book": lambda: raw})
    _folder(p, OVER)
    assert RUNNING in _run(p).actions[0].detail and any(RUNNING in str(k) for _a, k in logged)


def test_a_read_only_folder_does_not_stop_the_rest_and_the_report_names_it(roots, tmp_path) -> None:
    import os
    from src.core.retention import scratch
    from src.core.retention.errors import RetentionError
    p = _paths(roots, tmp_path, live=set(), book=_book(set(), {OVER}))
    base = _folder(p, OVER)
    stuck = make_file(base / "scratchpad" / "ro" / "inner.txt", 5, age_seconds=OLD)
    make_file(base / "scratchpad" / "zz" / "z.txt", 5, age_seconds=OLD)
    os.chmod(stuck.parent, 0o555)
    try:
        action = scratch.plan(p, 24)[0]
        with pytest.raises(RetentionError) as err:
            scratch.apply(action, p, 24)
        text = str(err.value)
        assert "removed 2 of 3" in text and str(stuck) in text
        assert not (base / "scratchpad" / "a.txt").exists() and not (base / "scratchpad" / "zz").exists() and stuck.exists()
    finally:
        os.chmod(stuck.parent, 0o755)


def test_a_registry_link_whose_target_is_missing_is_unknown(tmp_path) -> None:
    from src.core.attention.registry_index import live_session_uuids
    link = tmp_path / "sessions"
    link.symlink_to(tmp_path / "gone")
    assert live_session_uuids(str(link)) is None
    assert live_session_uuids(str(tmp_path / "plain-missing")) == frozenset()


def test_the_data_root_of_a_given_home_ignores_the_environment(tmp_path, monkeypatch) -> None:
    from src.config.platform_dirs import data_root_for_home
    monkeypatch.setenv("HOME", str(tmp_path / "fake"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert data_root_for_home(tmp_path / "real").is_relative_to(tmp_path / "real")
