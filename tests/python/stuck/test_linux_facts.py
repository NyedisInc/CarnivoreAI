
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional

import pytest

from src.core.background_work import linux_proc
from src.core.background_work.measured import ProcessSnapshot
from src.core.background_work.servers import ServerProbe
from src.core.conversation_writers import MeasureError
from src.core.stuck import constants as C
from src.core.stuck import process_facts as pf
from src.core.stuck.detectors import measured_kinds
from src.core.stuck.facts import StuckInputs

BOOT = 1_800_000_000
TICKS = 100


def fake_proc(root: Path, pid: int, comm: str = "zsh", start_ticks: int = 123_400, sockets: Optional[List[int]] = None) -> None:
    folder = root / str(pid)
    (folder / "fd").mkdir(parents=True)
    rest = ["S"] + ["0"] * 18 + [str(start_ticks)] + ["0"] * 5
    (folder / "stat").write_text("%d (%s) %s\n" % (pid, comm, " ".join(rest)))
    for n, inode in enumerate(sockets or []):
        os.symlink("socket:[%d]" % inode, folder / "fd" / str(n + 3))
    (root / "stat").write_text("cpu 1 2 3\nbtime %d\n" % BOOT)


def tcp_table(root: Path, listening: List[int], other: Optional[List[int]] = None) -> None:
    (root / "net").mkdir(exist_ok=True)
    head = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    rows = ["   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 %d 1 0\n" % i for i in listening]
    rows += ["   1: 0100007F:1F91 0100007F:C350 01 00000000:00000000 00:00000000 00000000  1000        0 %d 1 0\n" % i for i in other or []]
    (root / "net" / "tcp").write_text(head + "".join(rows))
    (root / "net" / "tcp6").write_text(head)


def test_start_is_boot_time_plus_start_ticks(tmp_path: Path) -> None:
    fake_proc(tmp_path, 4301, comm="tmux: server (x)", start_ticks=123_400)
    got = linux_proc.start_of(4301, proc_root=tmp_path, clock_ticks=TICKS)
    assert got == datetime.fromtimestamp(BOOT + 1234, tz=timezone.utc)


def test_start_is_none_when_the_process_or_the_boot_time_is_unreadable(tmp_path: Path) -> None:
    assert linux_proc.start_of(999, proc_root=tmp_path, clock_ticks=TICKS) is None
    fake_proc(tmp_path, 5)
    (tmp_path / "stat").write_text("cpu 1 2 3\n")
    assert linux_proc.start_of(5, proc_root=tmp_path, clock_ticks=TICKS) is None


def test_a_process_with_a_listening_socket_holds_a_listener(tmp_path: Path) -> None:
    fake_proc(tmp_path, 10, sockets=[111, 222])
    fake_proc(tmp_path, 11, sockets=[333])
    tcp_table(tmp_path, listening=[222], other=[333])
    assert linux_proc.pid_holds_listener(10, proc_root=tmp_path) is True
    assert linux_proc.pid_holds_listener(11, proc_root=tmp_path) is False


def test_a_gone_process_holds_none_and_an_unreadable_table_raises(tmp_path: Path) -> None:
    tcp_table(tmp_path, listening=[1])
    assert linux_proc.pid_holds_listener(404, proc_root=tmp_path) is False
    (tmp_path / "net" / "tcp").unlink()
    (tmp_path / "net" / "tcp6").unlink()
    fake_proc(tmp_path, 12, sockets=[1])
    with pytest.raises(MeasureError):
        linux_proc.pid_holds_listener(12, proc_root=tmp_path)


def test_server_probe_says_none_when_it_cannot_read_and_false_for_is_server() -> None:
    def broken(pid: int) -> bool:
        raise MeasureError("no table")

    probe = ServerProbe(holds_listener=broken)
    assert probe.server_state(1, "zsh", [1]) is None
    assert probe.is_server(1, "zsh", [1]) is False
    assert ServerProbe(holds_listener=lambda pid: pid == 2).server_state(1, "zsh", [1, 2]) is True


def _snapshot() -> ProcessSnapshot:
    cmd = "/bin/zsh -c source /u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'make build' < /dev/null"
    return ProcessSnapshot(parents={7: 1, 21: 7}, commands={7: "claude", 21: cmd})


def _io(start: Optional[datetime], server: Optional[bool]) -> pf.ProcessIO:
    return pf.ProcessIO(stdout_of=lambda pid: "/c/tasks/b1.output", start_of=lambda pid: start, mtime_of=lambda path: None,
                        is_server=lambda pid, command, tree: server)


@pytest.mark.parametrize("start,server", [(None, False), (datetime(2026, 12, 1, tzinfo=timezone.utc), None)])
def test_an_unreadable_start_or_probe_means_the_shell_kinds_are_not_measured(start: Optional[datetime], server: Optional[bool]) -> None:
    shells = pf.read_shells(7, _snapshot(), io=_io(start, server), owner_of={}, monitors=())
    assert shells is None
    kinds = measured_kinds(StuckInputs(now=datetime(2026, 12, 13, tzinfo=timezone.utc), shells=shells))
    assert not kinds & {C.KIND_LONG_SHELL, C.KIND_LEFTOVER_SHELL, C.KIND_SLEEP_LOOP}


def test_a_readable_start_and_probe_keep_the_shell_kinds_measured() -> None:
    when = datetime(2026, 12, 1, tzinfo=timezone.utc)
    shells = pf.read_shells(7, _snapshot(), io=_io(when, False), owner_of={}, monitors=())
    assert shells is not None and shells[0].start == when
    assert C.KIND_LONG_SHELL in measured_kinds(StuckInputs(now=when, shells=shells))
