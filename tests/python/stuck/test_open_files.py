
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Sequence

import pytest

from src.core.attention import output_holders as oh
from src.core.background_work.measured import ProcessSnapshot
from src.core.stuck import constants as C
from src.core.stuck import open_files as of
from src.core.stuck import process_facts as pf
from src.core.stuck.detectors import evaluate
from src.core.stuck.facts import StuckInputs

ME = os.getpid()

_HOLDER_SCRIPT = """
import json, os, sqlite3, sys, time
ready, spec = sys.argv[1], json.loads(sys.argv[2])
held = []
for item in spec:
    kind = item["kind"]
    if kind == "open":
        held.append(open(item["path"], item["mode"]))
    elif kind == "sqlite":
        conn = sqlite3.connect(item["path"])
        for stmt in item.get("sql", ()):
            conn.execute(stmt)
        conn.commit()
        held.append(conn)
    elif kind == "fifo":
        fd = os.open(item["path"], os.O_RDWR | os.O_NONBLOCK)
        os.write(fd, b"tick\\n")
        held.append(fd)
tmp = ready + ".tmp"
with open(tmp, "w") as f:
    f.write("ready")
os.replace(tmp, ready)
time.sleep(60)
"""


@contextlib.contextmanager
def _holder(tmp_path: Path, spec: Sequence[Dict[str, Any]], tag: str = "holder") -> Iterator[int]:
    ready = tmp_path / f".{tag}.ready"
    if ready.exists():
        ready.unlink()
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLDER_SCRIPT, str(ready), json.dumps(list(spec))],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not ready.exists():
            assert proc.poll() is None, f"holder child exited early with {proc.returncode}"
            time.sleep(0.02)
        assert ready.exists(), "holder child did not become ready in time"
        yield proc.pid
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _by_path(path: Path, pid: int = ME) -> of.OpenFile:
    held = of.read_open_files(pid, cap=4096) or []
    found = [f for f in held if f.path.endswith(path.name)]
    assert found, "descriptor not listed"
    return found[0]



@pytest.mark.skipif(sys.platform != "darwin", reason="libproc struct layout")
def test_the_libproc_struct_layout_matches_the_sdk_header() -> None:
    assert ctypes.sizeof(oh._ProcFileInfo) == 24 and oh._ProcFileInfo.fi_openflags.offset == 0
    assert oh._ProcFileInfo.fi_offset.offset == 8 and oh._ProcFileInfo.fi_guardflags.offset == 20
    assert ctypes.sizeof(oh._VnodeFdInfoWithPath) == 1200 and oh._VnodeFdInfoWithPath.pvip.offset == 24


def test_a_file_opened_read_only_is_not_writable_and_write_and_append_are(tmp_path: Path) -> None:
    for name in ("r.txt", "w.txt", "a.txt", "rw.txt"):
        (tmp_path / name).write_text("x")
    spec = [
        {"kind": "open", "path": str(tmp_path / "r.txt"), "mode": "rb"},
        {"kind": "open", "path": str(tmp_path / "w.txt"), "mode": "wb"},
        {"kind": "open", "path": str(tmp_path / "a.txt"), "mode": "ab"},
        {"kind": "open", "path": str(tmp_path / "rw.txt"), "mode": "r+b"},
    ]
    with _holder(tmp_path, spec) as pid:
        assert _by_path(tmp_path / "r.txt", pid=pid).writable is False
        assert _by_path(tmp_path / "w.txt", pid=pid).writable is True
        assert _by_path(tmp_path / "a.txt", pid=pid).writable is True
        assert _by_path(tmp_path / "rw.txt", pid=pid).writable is True


@pytest.mark.parametrize("text,expected", [("pos:\t0\nflags:\t0100001\nmnt_id:\t5\n", 0o100001), ("flags:\t02000002\n", 0o2000002), ("pos: 0\n", None), ("flags:\tzz\n", None)])
def test_the_linux_fdinfo_flags_are_parsed_as_octal(text: str, expected) -> None:
    assert of.parse_fdinfo_flags(text) == expected


@pytest.mark.parametrize("flags,writable", [(0o0, False), (0o1, True), (0o2, True), (0o2000000, False), (0o2000001, True), (0o2002, True)])
def test_the_linux_access_mode_decides_writable(flags: int, writable: bool) -> None:
    assert of.linux_flags_writable(flags) is writable


def test_a_process_that_cannot_be_read_gives_none_and_counts_nothing() -> None:
    assert of.read_open_files(2 ** 22 + 12345, cap=8) is None
    assert of.counting_log_paths(2 ** 22 + 12345, task_path=None, peers=()) == []



def _counted(pid: int, task: str = "/private/tmp/zed/tasks/t1.output", peers=()) -> List[str]:
    return [os.path.realpath(p) for p in of.counting_log_paths(pid, task_path=task, peers=peers)]


def test_a_plain_file_open_for_writing_counts_and_a_read_only_one_does_not(tmp_path: Path) -> None:
    out, src = tmp_path / "out.log", tmp_path / "in.log"
    src.write_text("x")
    spec = [{"kind": "open", "path": str(out), "mode": "ab"}, {"kind": "open", "path": str(src), "mode": "rb"}]
    with _holder(tmp_path, spec) as pid:
        counted = _counted(pid)
    assert os.path.realpath(out) in counted and os.path.realpath(src) not in counted


def test_sqlite_files_never_count_by_name_or_by_header(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    odd = tmp_path / "blob.bin"
    conn = sqlite3.connect(odd)
    conn.execute("CREATE TABLE t (a)")
    conn.commit()
    conn.close()
    plain = tmp_path / "plain.log"
    spec = [
        {"kind": "sqlite", "path": str(db), "sql": ["PRAGMA journal_mode=WAL", "CREATE TABLE t (a)"]},
        {"kind": "open", "path": str(plain), "mode": "ab"},
        {"kind": "open", "path": str(odd), "mode": "r+b"},
    ]
    with _holder(tmp_path, spec) as pid:
        counted = _counted(pid)
    names = {os.path.basename(p) for p in counted}
    assert "plain.log" in names
    assert not names & {"state.db", "state.db-wal", "state.db-shm", "blob.bin"}


@pytest.mark.parametrize("name", ["job.lock", "daemon.pid", "x.lck", "LOCK", "app.pidfile", "state.sqlite", "state.sqlite3", "a.db-journal", "a.db-wal", "a.db-shm"])
def test_lock_pid_and_database_names_never_count(name: str) -> None:
    assert of.is_excluded_name(name) is True


@pytest.mark.parametrize("name", ["samples.log", "out.txt", "run.ndjson", "locksmith.log", "pidgin.log"])
def test_ordinary_log_names_are_not_excluded(name: str) -> None:
    assert of.is_excluded_name(name) is False


def test_the_tool_output_file_and_its_task_directory_siblings_never_count(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    mine, sibling = tasks / "t1.output", tasks / "t2.output"
    spec = [{"kind": "open", "path": str(mine), "mode": "ab"}, {"kind": "open", "path": str(sibling), "mode": "ab"}]
    with _holder(tmp_path, spec) as pid:
        counted = _counted(pid, task=str(mine))
    assert os.path.realpath(sibling) not in counted and os.path.realpath(mine) not in counted


def test_a_file_another_process_also_holds_for_writing_never_counts(tmp_path: Path) -> None:
    shared, own = tmp_path / "shared.log", tmp_path / "own.log"
    with _holder(tmp_path, [{"kind": "open", "path": str(shared), "mode": "ab"}], tag="peer") as peer_pid:
        spec = [{"kind": "open", "path": str(shared), "mode": "ab"}, {"kind": "open", "path": str(own), "mode": "ab"}]
        with _holder(tmp_path, spec, tag="subject") as pid:
            counted = _counted(pid, peers=(peer_pid,))
            without_peer = _counted(pid)
    assert os.path.realpath(own) in counted and os.path.realpath(shared) not in counted
    assert os.path.realpath(shared) in without_peer


def test_too_many_peers_to_check_means_nothing_counts(tmp_path: Path) -> None:
    out = tmp_path / "o.log"
    with _holder(tmp_path, [{"kind": "open", "path": str(out), "mode": "ab"}]) as pid:
        assert _counted(pid, peers=tuple(range(10, 10 + C.OWN_LOG_MAX_PEERS + 1))) == []


def test_only_the_first_descriptors_are_examined(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = [{"kind": "open", "path": str(tmp_path / ("f%d.log" % i)), "mode": "ab"} for i in range(12)]
    with _holder(tmp_path, spec) as pid:
        few = of.read_open_files(pid, cap=5) or []
        assert len(few) == 5 and [f.fd for f in few] == sorted(f.fd for f in few)
        caps: List[int] = []
        real = of.read_open_files
        monkeypatch.setattr(of, "read_open_files", lambda p, *, cap: caps.append(cap) or real(p, cap=cap))
        of.counting_log_paths(pid, task_path=None, peers=(pid,))
    assert caps[0] == C.OWN_LOG_MAX_DESCRIPTORS and set(caps[1:]) <= {C.OWN_LOG_PEER_MAX_DESCRIPTORS}


@pytest.mark.parametrize("path", ["/Volumes/Share/x.log", "/Network/x", "/mnt/nas/x", "/dev/null", "/dev/ttys001", "x.log", "/tmp/x.log (deleted)", "/var/log/system.log",
                                  "/private/var/log/x.log", "/Users/alex/Library/Logs/app/x.log", "/var/db/x.log", "/proc/sys/vm/drop_caches",
                                  "/sys/fs/cgroup/x/cgroup.procs", "/Users/alex/Library/Mobile Documents/com~apple~CloudDocs/p/x.log",
                                  "/Users/alex/Library/CloudStorage/Box/x.log", "/Library/Mobile Documents"])
def test_paths_that_are_never_candidates(path: str) -> None:
    assert of.is_candidate_path(path) is False


def test_a_mount_root_path_is_never_opened_or_statted(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("file access under a mount root")

    monkeypatch.setattr(of.os, "stat", boom)
    monkeypatch.setattr(of.os, "open", boom)
    assert of.is_candidate_path("/Volumes/Share/x.log") is False and of.looks_like_database("/Volumes/Share/x.log") is True



CHILD = """
import sys, time
log = open(sys.argv[1], "ab")
print("ready", flush=True)
for _ in range(600):
    if sys.argv[2] == "write":
        log.write(b"tick\\n"); log.flush()
    time.sleep(0.1)
"""


@pytest.fixture
def spawned(tmp_path: Path) -> Iterator[Dict[str, object]]:
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    started: List[subprocess.Popen] = []

    def start(mode: str, log: Path, task_name: str):
        out = open(tasks / task_name, "wb")
        proc = subprocess.Popen([sys.executable, "-c", CHILD, str(log), mode], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        out.close()
        started.append(proc)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not log.exists():
            time.sleep(0.05)
        return proc

    yield {"start": start}
    for proc in started:
        proc.terminate()
        proc.wait(timeout=10)


def _facts(pid: int, log_age_seconds: float, task: Path):
    now = datetime.now(timezone.utc)
    snap = ProcessSnapshot(parents={ME: 1, pid: ME}, commands={ME: "claude", pid: "/opt/py/Python /private/tmp/zed/sampler.py /private/tmp/zed 72600"})
    io = pf.ProcessIO(stdout_of=pf.DEFAULT_IO.stdout_of, start_of=lambda p: now - timedelta(minutes=90), mtime_of=lambda p: now - timedelta(minutes=90),
                      log_mtime_of=pf.DEFAULT_IO.log_mtime_of, written_logs_of=pf.DEFAULT_IO.written_logs_of)
    shells = pf.read_shells(ME, snap, io=io, owner_of={}, monitors=(), now=now)
    return now, shells


def test_end_to_end_a_program_writing_its_own_log_is_quiet(tmp_path: Path, spawned) -> None:
    log = tmp_path / "own.log"
    proc = spawned["start"]("write", log, "t1.output")
    time.sleep(0.5)
    now, shells = _facts(proc.pid, 0, tmp_path / "tasks" / "t1.output")
    assert shells is not None and len(shells) == 1
    assert evaluate(StuckInputs(now=now, shells=shells)) == []


def test_end_to_end_a_program_whose_own_log_went_silent_is_flagged(tmp_path: Path, spawned) -> None:
    log = tmp_path / "own.log"
    proc = spawned["start"]("silent", log, "t2.output")
    old = time.time() - 40 * 60
    os.utime(log, (old, old))
    now, shells = _facts(proc.pid, 40 * 60, tmp_path / "tasks" / "t2.output")
    assert shells is not None
    assert [i.kind for i in evaluate(StuckInputs(now=now, shells=shells))] == [C.KIND_LONG_SHELL]



ICLOUD = "/Users/alex/Library/Mobile Documents/com~apple~CloudDocs/proj/x.log"


def test_the_real_home_icloud_roots_are_caught_too() -> None:
    home = os.path.realpath(os.path.expanduser("~"))
    assert of.under_cloud_path(home + "/Library/Mobile Documents/a/b") and of.under_cloud_path(home + "/Library/CloudStorage/Box/x")
    assert of.under_cloud_path(home + "/Library/Mobile Documents") and not of.under_cloud_path(home + "/Library/Mobile Documents2/x")
    assert not of.under_cloud_path("/private/tmp/zed/x.log")


def test_an_icloud_path_is_never_opened_or_statted(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("file access under an iCloud place")

    monkeypatch.setattr(of.os, "stat", boom)
    monkeypatch.setattr(of.os, "open", boom)
    assert of.looks_like_database(ICLOUD) is True
    assert of.is_candidate_path(ICLOUD) is False


def test_a_written_file_in_an_icloud_place_is_never_a_candidate_and_never_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    folder.mkdir(parents=True)
    plain = tmp_path / "plain.log"
    spec = [{"kind": "open", "path": str(folder / "x.log"), "mode": "ab"}, {"kind": "open", "path": str(plain), "mode": "ab"}]
    with _holder(tmp_path, spec) as pid:
        opened: List[str] = []
        real_open = of.os.open
        monkeypatch.setattr(of.os, "open", lambda path, *a, **k: opened.append(str(path)) or real_open(path, *a, **k))
        counted = [os.path.basename(p) for p in of.counting_log_paths(pid, task_path=None, peers=())]
    assert "x.log" not in counted and "plain.log" in counted
    assert not any("Mobile Documents" in p for p in opened)



def test_a_fifo_open_for_writing_is_not_a_regular_file_and_never_counts(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe.log"
    os.mkfifo(fifo)
    with _holder(tmp_path, [{"kind": "fifo", "path": str(fifo)}]) as pid:
        assert _by_path(fifo, pid=pid).writable is True and _by_path(fifo, pid=pid).regular is False
        assert os.path.realpath(fifo) not in _counted(pid)


def test_a_candidate_path_rule_is_applied_to_the_written_files(tmp_path: Path) -> None:
    shared = tmp_path / "Library" / "Logs" / "app"
    shared.mkdir(parents=True)
    with _holder(tmp_path, [{"kind": "open", "path": str(shared / "x.log"), "mode": "ab"}]) as pid:
        assert os.path.realpath(shared / "x.log") not in _counted(pid)


def test_a_file_that_cannot_be_read_counts_as_a_database_and_is_left_out(tmp_path: Path) -> None:
    assert of.looks_like_database(str(tmp_path / "missing.log")) is True
    locked = tmp_path / "locked.log"
    locked.write_text("x")
    with _holder(tmp_path, [{"kind": "open", "path": str(locked), "mode": "ab"}]) as pid:
        try:
            locked.chmod(0)
            if os.access(locked, os.R_OK):
                pytest.skip("running as a user that can read a mode 0 file")
            assert of.looks_like_database(str(locked)) is True
            assert os.path.realpath(locked) not in _counted(pid)
        finally:
            locked.chmod(0o600)
