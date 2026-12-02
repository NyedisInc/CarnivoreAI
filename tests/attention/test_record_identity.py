
import os
import subprocess
import time

from src.core.attention import record_identity as ri
from src.core.conversation_writers import same_process_start

START = "Thu Oct 15 15:52:02 2026"


class Clock:

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def make(answers, clock=None):
    calls = []

    def lstarts(pids):
        pids = sorted(pids)
        calls.append(pids)
        return answers if answers is None else {p: s for p, s in answers.items() if p in pids}

    return ri.RecordIdentity(lstarts=lstarts, clock=clock or Clock()), calls


def test_a_matching_lstart_is_proven_and_a_recycled_pid_is_not():
    identity, _ = make({1: START, 2: "Thu Oct 15 09:00:00 2026"})
    identity.refresh([(1, START), (2, START)])
    assert identity.proven(1, START) is True
    assert identity.proven(2, START) is False


def test_a_failed_ps_or_a_missing_procstart_is_unmeasured_never_proven():
    identity, _ = make(None)
    identity.refresh([(1, START)])
    assert identity.proven(1, START) is None
    assert identity.proven(1, None) is None


def test_proofs_are_batched_and_revalidated_every_thirty_seconds():
    clock = Clock()
    identity, calls = make({1: START, 2: START, 3: START}, clock)
    identity.refresh([(1, START), (2, START)])
    identity.refresh([(1, START), (2, START)])
    identity.refresh([(1, START), (2, START), (3, START)])
    clock.now += ri.REVALIDATE_SECONDS
    identity.refresh([(1, START), (2, START), (3, START)])
    assert calls == [[1, 2], [3], [1, 2, 3]]


def test_the_real_ps_reader_proves_this_process():
    pid = os.getpid()
    found = ri.read_lstarts([pid])
    assert found is not None and pid in found
    ours = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                          text=True, check=True).stdout.strip()
    assert " ".join(found[pid].split()) == " ".join(ours.split())


LINUX_LOCAL_PS = "Sun Nov 29 12:41:09 2026"
LINUX_UTC_PROC_START = "Sun Nov 29 17:41:09 2026"


def _eastern(monkeypatch):
    monkeypatch.setenv("TZ", "EST5EDT")
    time.tzset()


def test_a_linux_record_proves_ok_and_another_start_time_still_proves_stale(monkeypatch):
    _eastern(monkeypatch)
    try:
        identity, _ = make({1: LINUX_LOCAL_PS, 2: "Sun Nov 29 12:41:10 2026", 3: "Sun Nov 29 13:41:09 2026",
                            4: "Mon Nov  2 00:41:09 2026"})
        identity.refresh([(1, LINUX_UTC_PROC_START), (2, LINUX_UTC_PROC_START), (3, LINUX_UTC_PROC_START),
                          (4, "Mon Nov  2 05:41:09 2026")])
        assert identity.proven(1, LINUX_UTC_PROC_START) is True
        assert identity.proven(4, "Mon Nov  2 05:41:09 2026") is True
        assert identity.proven(3, LINUX_UTC_PROC_START) is False
        assert same_process_start(LINUX_LOCAL_PS, "Sun Nov 29 17:41:10 2026", slack_seconds=1.0) is True
        assert same_process_start(LINUX_LOCAL_PS, "Sun Nov 29 17:41:10 2026", slack_seconds=0.0) is False
        assert same_process_start(LINUX_LOCAL_PS, "Sun Nov 29 17:41:12 2026", slack_seconds=1.0) is False
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_start_text_we_cannot_parse_is_unmeasured_not_stale():
    identity, _ = make({1: "Mo 30. Nov 15:37:33 2026"})
    identity.refresh([(1, LINUX_UTC_PROC_START)])
    assert identity.proven(1, LINUX_UTC_PROC_START) is None
    identity, _ = make({1: LINUX_LOCAL_PS})
    identity.refresh([(1, "an iso string 2026-11-29T17:41:09Z")])
    assert identity.proven(1, "an iso string 2026-11-29T17:41:09Z") is None


def test_ps_off_macos_runs_in_the_c_locale_like_claude_does(monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(argv, 0, b"      1 Sun Nov 29 12:41:09 2026\n", b"")

    monkeypatch.setattr(ri.libproc_snapshot, "start_text", lambda pids: None)
    monkeypatch.setattr(ri.subprocess, "run", fake_run)
    assert ri.read_lstarts([1]) == {1: LINUX_LOCAL_PS}
    assert seen["env"]["LC_ALL"] == "C"


def test_an_unparseable_pair_is_not_re_asked_until_revalidation():
    identity, calls = make({1: "Mo 30. Nov 15:37:33 2026"})
    identity.refresh([(1, LINUX_UTC_PROC_START)])
    identity.refresh([(1, LINUX_UTC_PROC_START)])
    assert len(calls) == 1


def test_the_platform_slack_is_one_second_on_linux_and_zero_elsewhere():
    import sys
    from src.core.conversation_writers import LSTART_SLACK_SECONDS
    assert LSTART_SLACK_SECONDS == (1.0 if sys.platform.startswith("linux") else 0.0)


def test_linux_tick_count_procstart_is_proven_against_ps_ctime(monkeypatch):
    import calendar
    from src.core import conversation_writers as cw

    boot = calendar.timegm(time.strptime("Thu Oct 15 00:00:00 2026", "%a %b %d %H:%M:%S %Y"))
    monkeypatch.setattr(cw.sys, "platform", "linux")
    monkeypatch.setattr(cw, "_boot_epoch", lambda: boot)
    monkeypatch.setattr(cw.os, "sysconf", lambda name: 100)
    ticks = str(3600 * 100 + 50)
    local = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(boot + 3600))
    other = time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(boot + 3700))
    identity, _ = make({1: local, 2: other})
    identity.refresh([(1, ticks), (2, ticks)])
    assert identity.proven(1, ticks) is True
    assert identity.proven(2, ticks) is False
    assert cw.lstart_parseable("not a number") is False
