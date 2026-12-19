"""The third review of "this is expected" (2026-12-12): what counts as damage, the lock-protected set-aside, a thread that cannot start,
a locked first read, the not-running list, unreadable shells, and the toast bounds."""

from __future__ import annotations

import fcntl
import inspect
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import structlog

from src.core.stuck import constants as C
from src.core.stuck.detectors import long_shells
from src.core.stuck.expected import split_items
from src.core.stuck.expected_store import ExpectedStore, ExpectedStoreError, _is_damaged, _set_aside
from src.core.stuck.facts import ShellFact, StuckInputs
from src.core.stuck.model import StuckItem
from src.core.stuck.notice import make_stuck_notice_raiser
from src.models import Toast

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def shell(text="listener --wait", pid=7, kind=C.KIND_LONG_SHELL) -> StuckItem:
    return StuckItem(kind, NOW, text, (pid,), "shell:%d:1" % pid, text)


def _kept(folder: Path) -> list:
    return [p for p in folder.iterdir() if C.EXPECTED_DAMAGED_SUFFIX in p.name]


def _error(code: int) -> sqlite3.DatabaseError:
    exc = sqlite3.DatabaseError("x")
    exc.sqlite_errorcode = code
    return exc


@pytest.mark.parametrize("code,damaged", [(sqlite3.SQLITE_CORRUPT, True), (sqlite3.SQLITE_NOTADB, True), (sqlite3.SQLITE_AUTH, False),
                                          (sqlite3.SQLITE_READONLY, False), (sqlite3.SQLITE_FULL, False), (sqlite3.SQLITE_BUSY, False)])
def test_only_the_corrupt_and_not_a_database_codes_count_as_damage(code, damaged):
    assert _is_damaged(_error(code)) is damaged


def test_a_refused_write_never_moves_the_file_aside(tmp_path: Path, monkeypatch):
    path = tmp_path / "e.db"
    store = ExpectedStore(path)
    store.mark("u1", shell(), NOW)

    def refused(_path, _apply):
        raise _error(sqlite3.SQLITE_AUTH)
    monkeypatch.setattr(ExpectedStore, "_run", staticmethod(refused))
    with pytest.raises(ExpectedStoreError):
        store.mark("u1", shell("other"), NOW)
    assert path.exists() and not _kept(tmp_path)


def test_a_file_another_process_already_healed_is_not_moved(tmp_path: Path, monkeypatch):
    path = tmp_path / "e.db"
    ExpectedStore(path).mark("u1", shell(), NOW)
    real, calls = ExpectedStore._run, []

    def first_says_damaged(p, apply):
        calls.append(1)
        if len(calls) == 1:
            raise _error(sqlite3.SQLITE_NOTADB)
        real(p, apply)
    monkeypatch.setattr(ExpectedStore, "_run", staticmethod(first_says_damaged))
    store = ExpectedStore(path)
    store.mark("u1", shell("other"), NOW)
    assert not _kept(tmp_path) and len(calls) == 2
    assert len(ExpectedStore(path).marks_for("u1") or {}) == 2


def test_the_set_aside_waits_for_the_lock_every_process_shares_and_looks_again(tmp_path: Path):
    path = tmp_path / "e.db"
    path.write_bytes(b"x" * 5000)
    holder = os.open(tmp_path / "e.db.lock", os.O_RDWR | os.O_CREAT)
    fcntl.flock(holder, fcntl.LOCK_EX)
    done = []
    worker = threading.Thread(target=lambda: done.append(_set_aside(path)))
    worker.start()
    time.sleep(0.15)
    assert not done and path.read_bytes() == b"x" * 5000
    path.write_bytes(b"")
    fcntl.flock(holder, fcntl.LOCK_UN)
    os.close(holder)
    worker.join(2)
    assert done == [True] and path.exists() and not _kept(tmp_path)


def test_a_writer_thread_that_cannot_start_never_reaches_the_listing_pass(tmp_path: Path):
    clock, starts = [0.0], []

    def cannot_start(work):
        starts.append(1)
        raise RuntimeError("can't start new thread")
    store = ExpectedStore(tmp_path / "e.db", clock=lambda: clock[0], spawn=cannot_start)
    item = shell()
    store.mark("u1", item, NOW - timedelta(days=2))
    with structlog.testing.capture_logs() as logs:
        store.touch("u1", [item.key], NOW)
        store.touch("u1", [item.key], NOW)
    assert starts == [1] and [e["event"] for e in logs] == ["stuck_expected_touch_failed"]
    assert store._flushing is False
    clock[0] += C.EXPECTED_RETRY_SECONDS
    store.touch("u1", [item.key], NOW)
    assert starts == [1, 1]


def test_the_first_read_on_the_loop_does_not_wait_on_a_locked_file(tmp_path: Path):
    path = tmp_path / "e.db"
    ExpectedStore(path).mark("u1", shell(), NOW)
    clock = [0.0]
    fresh = ExpectedStore(path, clock=lambda: clock[0])
    lock = sqlite3.connect(path, isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        started = time.monotonic()
        assert fresh.marks_for("u1") is None
        assert time.monotonic() - started < 0.1
        assert fresh.marks_for("u1") is None
    finally:
        lock.execute("ROLLBACK")
        lock.close()
    clock[0] += C.EXPECTED_BUSY_RETRY_SECONDS
    assert len((fresh.marks_for("u1") or {})) == 1


def test_only_a_marked_command_is_listed_when_it_is_not_running(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db")
    command, freeze = shell("listener --wait"), StuckItem(C.KIND_FROZEN_PANE, NOW, "busy", (), "pane", "", "screen:abc")
    tool = StuckItem(C.KIND_OPEN_TOOL_CALL, NOW, "tool", (), "tool", "", "tool:x:1")
    agent = StuckItem(C.KIND_PARKED_WAIT, NOW, "agent", (), "parked", "", "agent:a1")
    for it in (command, freeze, tool, agent):
        store.mark("u1", it, NOW)
    split = split_items("u1", [], store=store, at=NOW)
    assert [m.key for m in split.dormant] == [command.key]
    split = split_items("u1", [freeze], store=store, at=NOW)
    assert split.expected == (freeze,) and [m.key for m in split.dormant] == [command.key]


def test_the_row_count_includes_a_marked_command_that_is_not_running(tmp_path: Path):
    import src.api.parked_work_listing as listing

    store = ExpectedStore(tmp_path / "e.db")
    store.mark("u1", shell(), NOW)
    view = split_items("u1", [], store=store, at=NOW)
    assert view.expected == () and listing.stuck_expected_for(view) == 1
    freeze = StuckItem(C.KIND_FROZEN_PANE, NOW, "busy", (), "pane", "", "screen:abc")
    store.mark("u1", freeze, NOW)
    assert listing.stuck_expected_for(split_items("u1", [freeze], store=store, at=NOW)) == 2
    assert listing.stuck_expected_for(split_items("u1", [], store=store, at=NOW)) == 1


def test_shells_whose_command_cannot_be_read_are_keyed_on_their_own_process(tmp_path: Path):
    def unreadable(pid: int) -> ShellFact:
        return ShellFact(pid, NOW - 5 * HOUR, "t%d" % pid, "", NOW - 4 * HOUR)

    items = long_shells(StuckInputs(now=NOW, shells=(unreadable(10), unreadable(11))))
    assert len(items) == 2 and items[0].key != items[1].key
    store = ExpectedStore(tmp_path / "e.db")
    store.mark("u1", items[0], NOW)
    split = split_items("u1", items, store=store, at=NOW)
    assert split.expected == (items[0],) and split.active == (items[1],)


def test_the_process_read_gives_an_unreadable_command_no_hash():
    from src.core.background_work.measured import ProcessSnapshot
    from src.core.stuck import process_facts as P

    fields = {"ok": True, "parents": {10: 1, 20: 10}, "commands": {10: "claude", 20: "/bin/zsh -c"}, "rows": None}
    snap = ProcessSnapshot(**{k: v for k, v in fields.items() if k in inspect.signature(ProcessSnapshot).parameters})
    io = P.ProcessIO(stdout_of=lambda p: "/private/tmp/claude-501/x/tasks/abc123.output", start_of=lambda p: NOW, mtime_of=lambda p: NOW)
    shells = P.read_shells(10, snap, io=io, owner_of={}, monitors=[])
    assert shells and shells[0].command_hash == ""


class _Manager:
    def __init__(self) -> None:
        self._notification_policy_store = object()
        self.toasts = []

    def notification_policy_stamp(self, session_id):
        return SimpleNamespace(suppresses=False)

    def record_toast(self, **kw):
        self.toasts.append(kw)
        return Toast(id=f"t{len(self.toasts)}", session_id=kw["session_id"], kind=kw["kind"], title=kw["title"], body=kw["body"],
                     created_at=datetime.now(timezone.utc))


def _obs(items):
    return SimpleNamespace(evidence=SimpleNamespace(stuck=items))


def test_a_flood_raises_at_most_twenty_toasts_in_one_pass():
    manager = _Manager()
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: True)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, _obs(()))
    flood = tuple(shell("cmd %d" % n, pid=100 + n) for n in range(60))
    raiser(target, _obs(flood))
    assert len(manager.toasts) == C.MAX_ITEMS
    for expected_total in (2 * C.MAX_ITEMS, 60, 60):
        raiser(target, _obs(flood))
        assert len(manager.toasts) == expected_total


def test_two_shells_running_one_command_raise_one_toast_even_when_the_second_comes_later():
    manager = _Manager()
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: True)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, _obs(()))
    raiser(target, _obs((shell("make build", pid=7), shell("make build", pid=8))))
    assert len(manager.toasts) == 1
    raiser(target, _obs((shell("make build", pid=7), shell("make build", pid=8), shell("make build", pid=9))))
    assert len(manager.toasts) == 1


def _repo_text(relative: str) -> str:
    return (Path(__file__).resolve().parents[3] / relative).read_text(encoding="utf-8")


def test_the_monitor_document_states_the_storage_and_the_routes_once_and_says_an_empty_file_is_reused():
    doc = _repo_text("docs/stuck-monitor.md")
    assert doc.count("Routes, all documented") == 1 and doc.count("Bounded at 50 marks per session") == 1
    assert not [line for line in doc.splitlines() if line.startswith("  ") and "Storage: `stuck_expected.db`" in line]
    for text in (doc, _repo_text("docs/DECISIONS.md")):
        assert "a damaged or empty file is set aside" not in text and "or an empty one is set aside" not in text
    assert "An empty file is not damaged: it is reused" in doc


def test_the_mark_route_docstring_describes_the_keying_the_code_has():
    from src.api.stuck import routes

    doc = routes.mark_stuck_expected.__doc__ or ""
    assert "parked agent is keyed on its command" not in doc and "its own id" in doc


def _two_shell_snapshot():
    from src.core.background_work.measured import ProcessSnapshot

    wrapped = "/bin/zsh -c source /Users/u/.claude/shell-snapshots/s.sh && eval 'sleep 99' < /dev/null && pwd -P >| /tmp/c"
    fields = {"ok": True, "parents": {10: 1, 20: 10, 21: 10}, "commands": {10: "claude", 20: wrapped, 21: wrapped}, "rows": None}
    return ProcessSnapshot(**{k: v for k, v in fields.items() if k in inspect.signature(ProcessSnapshot).parameters})


def test_a_shell_whose_process_is_gone_is_skipped_and_the_others_are_still_measured() -> None:
    from src.core.stuck import process_facts as P

    gone = {21}
    io = P.ProcessIO(stdout_of=lambda p: "/private/tmp/claude-501/x/tasks/abc123.output", start_of=lambda p: None if p in gone else NOW,
                     mtime_of=lambda p: NOW, alive=lambda p: p not in gone)
    shells = P.read_shells(10, _two_shell_snapshot(), io=io, owner_of={}, monitors=[])
    assert shells is not None and [s.pid for s in shells] == [20]


def test_a_live_shell_whose_start_cannot_be_read_still_means_not_measured() -> None:
    from src.core.stuck import process_facts as P

    io = P.ProcessIO(stdout_of=lambda p: "/private/tmp/claude-501/x/tasks/abc123.output", start_of=lambda p: None if p == 21 else NOW,
                     mtime_of=lambda p: NOW, alive=lambda p: True)
    assert P.read_shells(10, _two_shell_snapshot(), io=io, owner_of={}, monitors=[]) is None


def test_the_real_process_io_knows_a_live_pid_from_a_gone_one() -> None:
    """The production ``DEFAULT_IO`` is wired with the real liveness check (without it every pid reads alive and the skip never happens).

    Signals only this test's own pid (signal 0 sends nothing) and a child this test spawned and reaped.
    """
    import subprocess
    import sys

    from src.core.stuck import process_facts as P

    assert P.DEFAULT_IO.alive(os.getpid()) is True
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert P.DEFAULT_IO.alive(child.pid) is False
