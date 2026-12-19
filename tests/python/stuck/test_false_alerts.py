
from __future__ import annotations

import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from src.core.background_work.measured import ProcessSnapshot
from src.core.stuck import constants as C
from src.core.stuck import process_facts as pf
from src.core.stuck import open_files as of
from src.core.stuck.detectors import evaluate
from src.core.stuck.facts import StuckInputs

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)
HOUR = 60 * MIN
CLAUDE, SHELL = 7, 21
TASK_FILE = "/c/tasks/b1.output"
WRAP = "/bin/zsh -c source /u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval '%s' < /dev/null"
PAD = " ".join("--arg%d=value" % i for i in range(20))
SSH_CHILD = ("ssh -o ConnectTimeout=20 -o ServerAliveInterval=30 -J ops@jump.example.test ops@app.example.test "
             "sudo timeout 5400 tail -n 0 -F /var/log/alpha/access.json /var/log/alpha/error.log /var/log/beta/audit.json")
SSH_TEXT = ("ssh -o ConnectTimeout=20 -o ServerAliveInterval=30 -J ops@jump.example.test ops@app.example.test "
            "'sudo timeout 5400 tail -n 0 -F /var/log/alpha/access.json /var/log/alpha/error.log /var/log/beta/audit.json'")


def shells_for(command: str, children: Tuple[Tuple[str, Optional[timedelta]], ...] = (), *, shell_age: timedelta = 90 * MIN,
               output_age: Optional[timedelta] = None, child_stdout: Optional[str] = None, log_age: Optional[timedelta] = None):
    commands: Dict[int, str] = {CLAUDE: "claude", SHELL: WRAP % command}
    parents = {CLAUDE: 1, SHELL: CLAUDE}
    starts = {SHELL: NOW - shell_age}
    stdout = {pid: TASK_FILE for pid in (SHELL,)}
    for n, (line, age) in enumerate(children, start=SHELL + 1):
        commands[n], parents[n] = line, SHELL
        stdout[n] = child_stdout or TASK_FILE
        if age is not None:
            starts[n] = NOW - age
    out_at = NOW - (output_age if output_age is not None else shell_age)
    io = pf.ProcessIO(stdout_of=lambda pid: stdout.get(pid), start_of=lambda pid: starts.get(pid), mtime_of=lambda path: out_at,
                      is_server=lambda pid, cmd, tree: False,
                      log_mtime_of=lambda path: None if log_age is None else NOW - log_age)
    return pf.read_shells(CLAUDE, ProcessSnapshot(parents=parents, commands=commands), io=io, owner_of={}, monitors=(), now=NOW)


def kinds(shells) -> List[str]:
    return [item.kind for item in evaluate(StuckInputs(now=NOW, shells=shells))]



@pytest.mark.parametrize("hung", [
    "python3 - <<'EOF'\n%s\ndef f() -> int:\n    return 1\nEOF" % PAD,
    "python3 -c '%s\nif x > 3: hang()'" % PAD,
    "kubectl get pods %s | jq '.items[] | select(.n > 3)'" % PAD,
    "gh issue create %s --body 'use tail -F to follow'" % PAD,
    "ssh host '%s && cd /srv && ./deploy.sh > /tmp/d.log'" % PAD,
    "cat x %s > /dev/null; sleep_forever_job" % PAD,
])
def test_a_marker_past_the_cut_or_inside_quotes_does_not_make_a_hung_command_quiet(hung: str) -> None:
    shells = shells_for(hung, children=(("/usr/bin/python3 job.py", 90 * MIN),))
    assert shells is not None and ">" not in shells[0].text and "tail -F" not in shells[0].text
    assert kinds(shells) == [C.KIND_LONG_SHELL]


def test_the_full_command_never_reaches_the_item() -> None:
    shells = shells_for("make build %s" % ("x" * 400))
    items = evaluate(StuckInputs(now=NOW, shells=shells))
    assert [i.kind for i in items] == [C.KIND_LONG_SHELL]
    assert "x" * 400 not in repr(items) and "x" * 400 not in repr(shells)



@pytest.mark.parametrize("text,child_stdout", [(SSH_TEXT, None), (SSH_TEXT + " > /private/tmp/x/proxy-test-live.log 2>&1", "/private/tmp/x/proxy-test-live.log")])
def test_the_real_ssh_follow_shape_is_quiet_with_and_without_the_redirect(text: str, child_stdout: Optional[str]) -> None:
    assert kinds(shells_for(text, children=((SSH_CHILD, 90 * MIN),), child_stdout=child_stdout, log_age=60 * MIN)) == []


def test_a_local_sudo_timeout_tail_is_quiet() -> None:
    child = "sudo timeout 5400 tail -n 0 -F /var/log/a /var/log/b /var/log/c"
    assert kinds(shells_for("sudo timeout 5400 tail -n 0 -F a b c", children=((child, 90 * MIN),))) == []


@pytest.mark.parametrize("child", [
    "ssh ops@app.example.test cd /srv && tail -f y", "ssh ops@app.example.test ./watch-things.sh tail", "ssh ops@app.example.test tail -n 5 y",
    "ssh ops@app.example.test", "tail -n 5 y", "curl -f https://example.test/x", "ssh -Z ops@app.example.test tail -f y",
])
def test_a_remote_command_that_does_not_start_with_a_follower_is_still_flagged(child: str) -> None:
    assert kinds(shells_for("run-it", children=((child, 90 * MIN),))) == [C.KIND_LONG_SHELL]


def test_a_follower_beside_another_child_is_not_quiet() -> None:
    both = (("tail -f /var/log/x", 90 * MIN), ("curl https://example.test/slow", 90 * MIN))
    assert kinds(shells_for("run-it", children=both)) == [C.KIND_LONG_SHELL]



JOB = (("/usr/bin/python3 job.py", 90 * MIN),)


def test_a_child_writing_its_own_growing_log_is_judged_by_that_log() -> None:
    assert kinds(shells_for("run-job", JOB, child_stdout="/var/tmp/job.log", log_age=2 * MIN)) == []


def test_a_child_whose_own_log_is_silent_is_still_flagged() -> None:
    assert kinds(shells_for("run-job", JOB, child_stdout="/var/tmp/job.log", log_age=40 * MIN)) == [C.KIND_LONG_SHELL]


@pytest.mark.parametrize("target", ["/dev/null", "/dev/ttys004", None, "relative.log", "/var/tmp/job.log (deleted)"])
def test_no_own_log_from_devnull_a_pipe_or_an_unreadable_descriptor(target: Optional[str]) -> None:
    shells = shells_for("run-job", JOB, child_stdout=target, log_age=1 * MIN)
    assert kinds(shells) == [C.KIND_LONG_SHELL]


def test_a_job_with_two_children_is_not_judged_by_a_log() -> None:
    two = (("/usr/bin/python3 job.py", 90 * MIN), ("curl https://example.test/slow", 90 * MIN))
    assert kinds(shells_for("run-job", two, child_stdout="/var/tmp/job.log", log_age=1 * MIN)) == [C.KIND_LONG_SHELL]


def test_the_newer_of_the_tool_file_and_the_log_is_the_last_output() -> None:
    shells = shells_for("run-job", JOB, output_age=16 * MIN, child_stdout="/var/tmp/job.log", log_age=40 * MIN)
    assert shells is not None and shells[0].output_at == NOW - 16 * MIN
    items = evaluate(StuckInputs(now=NOW, shells=shells))
    assert [i.kind for i in items] == [C.KIND_LONG_SHELL] and items[0].since == NOW - 16 * MIN


def _real_io(stdout_path: str) -> pf.ProcessIO:
    return pf.ProcessIO(stdout_of=lambda pid: TASK_FILE if pid == SHELL else stdout_path, start_of=lambda pid: NOW - 90 * MIN,
                        mtime_of=lambda path: NOW - 90 * MIN, log_mtime_of=pf._regular_file_mtime)


def _kinds_with_real_reader(stdout_path: str) -> List[str]:
    snap = ProcessSnapshot(parents={CLAUDE: 1, SHELL: CLAUDE, 30: SHELL}, commands={CLAUDE: "claude", SHELL: WRAP % "run-job", 30: "job"})
    return kinds(pf.read_shells(CLAUDE, snap, io=_real_io(stdout_path), owner_of={}, monitors=(), now=NOW))


def test_only_a_regular_file_counts_as_an_own_log(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    regular = tmp_path / "job.log"
    regular.write_text("x")
    os.utime(regular, (NOW.timestamp(), NOW.timestamp()))
    assert pf._regular_file_mtime(str(tmp_path)) is None and pf._regular_file_mtime(str(fifo)) is None
    assert pf._regular_file_mtime(str(regular)) is not None
    assert _kinds_with_real_reader(str(tmp_path)) == [C.KIND_LONG_SHELL]
    assert _kinds_with_real_reader(str(fifo)) == [C.KIND_LONG_SHELL]
    assert _kinds_with_real_reader(str(regular)) == []


@pytest.mark.parametrize("path", ["/Volumes/Share/job.log", "/Network/x.log", "/net/h/x.log", "/mnt/nas/x.log", "/media/u/x.log", "/run/media/u/x.log", "/mnt"])
def test_a_log_under_a_mount_root_is_never_statted(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("stat on a mount root path")

    monkeypatch.setattr(pf.os, "stat", boom)
    assert pf._regular_file_mtime(path) is None
    assert _kinds_with_real_reader(path) == [C.KIND_LONG_SHELL]


def test_a_lookalike_of_a_mount_root_is_still_read(tmp_path: Path) -> None:
    assert of.under_mount_root("/Volumes2/x.log") is False and of.under_mount_root("/private/tmp/mnt/x.log") is False


def test_an_own_log_is_read_only_for_a_shell_old_and_quiet_enough_to_be_judged() -> None:
    calls: List[int] = []
    io = pf.ProcessIO(stdout_of=lambda pid: calls.append(pid) or TASK_FILE, start_of=lambda pid: NOW - 20 * MIN, mtime_of=lambda p: NOW - 20 * MIN)
    snap = ProcessSnapshot(parents={CLAUDE: 1, SHELL: CLAUDE, 30: SHELL}, commands={CLAUDE: "claude", SHELL: WRAP % "x", 30: "job"})
    pf.read_shells(CLAUDE, snap, io=io, owner_of={}, monitors=(), now=NOW)
    assert calls == [SHELL]



DATE_SLEEP = "s=$(( $(date -j -f '%Y-%m-%d %H:%M' '2026-12-14 18:00' +%s) - $(date +%s) )); /bin/sleep $s; echo done"


def test_the_live_timer_shape_is_quiet_until_the_sleep_ends_and_then_judged_as_before() -> None:
    assert kinds(shells_for(DATE_SLEEP, (("/bin/sleep 24240", 90 * MIN),))) == []
    assert kinds(shells_for("sleep 5400; echo", (("sleep 5400", 90 * MIN),), shell_age=91 * MIN)) == []
    over = timedelta(seconds=5400) + C.TIMER_GRACE + MIN
    assert kinds(shells_for("sleep 5400; echo", (("sleep 5400", over),), shell_age=over)) == [C.KIND_LONG_SHELL]


def test_a_background_sleep_beside_a_hung_command_is_not_a_timer() -> None:
    both = (("sleep 99999", 90 * MIN), ("curl https://example.test/slow", 90 * MIN))
    assert kinds(shells_for("sleep 99999 & curl https://example.test/slow", both)) == [C.KIND_LONG_SHELL]


def test_a_huge_sleep_covers_at_most_the_cap() -> None:
    assert kinds(shells_for("sleep 999999999", (("sleep 999999999", 10 * HOUR),), shell_age=10 * HOUR)) == []
    past = C.TIMER_MAX_COVER + C.TIMER_GRACE + MIN
    assert kinds(shells_for("sleep 999999999", (("sleep 999999999", past),), shell_age=past)) == [C.KIND_LONG_SHELL]


@pytest.mark.parametrize("loop", [
    "while true; do sleep 1800; check; done", "until ! pgrep -f x; do sleep 1800; done", "for i in 1 2 3; do sleep 1800; done",
    "while :; do /bin/sleep $n; done",
])
def test_a_sleep_poll_loop_is_never_a_timer(loop: str) -> None:
    assert kinds(shells_for(loop, (("sleep 1800", 90 * MIN),))) == [C.KIND_LONG_SHELL]


def test_a_poll_loop_with_a_sleep_still_running_is_never_a_timer() -> None:
    assert kinds(shells_for("while true; do sleep 24240; check; done", (("sleep 24240", 90 * MIN),))) == [C.KIND_LONG_SHELL]
    assert kinds(shells_for("DONE_LATER=1 sleep 24240", (("sleep 24240", 90 * MIN),))) == []


def test_a_sleep_that_restarted_after_the_last_output_gives_no_cover() -> None:
    assert kinds(shells_for("./poll.sh", (("sleep 1800", 10 * MIN),), output_age=90 * MIN)) == [C.KIND_LONG_SHELL]


def test_a_sleep_that_began_well_before_the_last_output_gives_no_cover() -> None:
    assert kinds(shells_for("./job.sh", (("sleep 24240", 90 * MIN),), output_age=60 * MIN)) == [C.KIND_LONG_SHELL]


@pytest.mark.parametrize("sleep_cmd", ["sleep infinity", "sleep abc", "sleep", "sleep -5", "sleep 5x", "sleep 1e9", "/usr/bin/sleepwalker 24240"])
def test_an_unparseable_sleep_is_not_a_timer(sleep_cmd: str) -> None:
    assert kinds(shells_for("run-it", ((sleep_cmd, 90 * MIN),))) == [C.KIND_LONG_SHELL]


def test_an_unreadable_sleep_start_is_not_a_timer() -> None:
    assert kinds(shells_for("run-it", (("sleep 24240", None),))) == [C.KIND_LONG_SHELL]


def test_a_long_silent_command_with_no_redirect_is_still_flagged() -> None:
    assert kinds(shells_for("ssh ops@app.example.test 'sudo find / -name core'", (("ssh ops@app.example.test sudo find / -name core", 90 * MIN),))) == [C.KIND_LONG_SHELL]
