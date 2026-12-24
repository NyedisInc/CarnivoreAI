
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

import pytest

from src.core.background_work.measured import ProcessSnapshot
from src.core.stuck import constants as C
from src.core.stuck import process_facts as pf
from src.core.stuck.detectors import evaluate
from src.core.stuck.facts import StuckInputs
from src.core.stuck.model import command_identity

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)
CLAUDE, SHELL = 7, 21
TASK_FILE = "/private/tmp/c/tasks/b1.output"
SAMPLER = "/opt/py/Python /private/tmp/zed/sampler.py /private/tmp/zed 72600"
LOG = "/private/tmp/zed/samples.log"


def replaced(command: str, children: Tuple[str, ...] = (), *, shell_age: timedelta = 90 * MIN, log_age: Optional[timedelta] = None,
             logs: Sequence[str] = (LOG,), calls: Optional[List[int]] = None, pid: int = SHELL,
             touched: Optional[List[str]] = None):
    commands: Dict[int, str] = {CLAUDE: "claude", pid: command}
    parents = {CLAUDE: 1, pid: CLAUDE}
    for n, line in enumerate(children, start=pid + 1):
        commands[n], parents[n] = line, pid

    def written(program: int, task_path: Optional[str], peers: Sequence[int]) -> List[str]:
        if calls is not None:
            calls.append(program)
        return list(logs)

    def log_mtime(path: str) -> Optional[datetime]:
        if touched is not None:
            touched.append(path)
        return None if log_age is None else NOW - log_age

    io = pf.ProcessIO(stdout_of=lambda p: TASK_FILE if p == pid else None, start_of=lambda p: NOW - shell_age, mtime_of=lambda path: NOW - shell_age,
                      log_mtime_of=log_mtime, written_logs_of=written)
    return pf.read_shells(CLAUDE, ProcessSnapshot(parents=parents, commands=commands), io=io, owner_of={}, monitors=(), now=NOW)


def _peers_seen(command: str, children: Tuple[str, ...]) -> Tuple[List[int], List[int]]:
    seen: List[Tuple[int, List[int]]] = []
    commands = {CLAUDE: "claude", SHELL: command, 90: "mcp-server"}
    parents = {CLAUDE: 1, SHELL: CLAUDE, 90: CLAUDE}
    for n, line in enumerate(children, start=SHELL + 1):
        commands[n], parents[n] = line, SHELL
    io = pf.ProcessIO(stdout_of=lambda p: TASK_FILE if p == SHELL else None, start_of=lambda p: NOW - 90 * MIN, mtime_of=lambda path: NOW - 90 * MIN,
                      written_logs_of=lambda pid, task, peers: seen.append((pid, list(peers))) or [])
    pf.read_shells(CLAUDE, ProcessSnapshot(parents=parents, commands=commands), io=io, owner_of={}, monitors=(), now=NOW)
    return seen[0][1], [seen[0][0]]


def test_claude_the_other_children_and_the_shell_are_the_peers_that_must_not_hold_the_file() -> None:
    wrapped = "/bin/zsh -c source /u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'run-job' < /dev/null"
    peers, program = _peers_seen(wrapped, ("python3 job.py",))
    assert program == [SHELL + 1] and CLAUDE in peers and SHELL in peers and 90 in peers and program[0] not in peers
    peers, program = _peers_seen(SAMPLER, ())
    assert program == [SHELL] and CLAUDE in peers and 90 in peers and SHELL not in peers


def test_a_log_stamped_in_the_future_never_excuses_a_hang() -> None:
    future = replaced(SAMPLER, log_age=-30 * 24 * 60 * MIN)
    assert future is not None and future[0].output_at == NOW - 90 * MIN
    assert kinds(future) == [C.KIND_LONG_SHELL]


def test_a_log_written_while_the_pass_reads_is_a_busy_program() -> None:
    busy = replaced(SAMPLER, log_age=-timedelta(seconds=1))
    assert busy is not None and busy[0].output_at == NOW and kinds(busy) == []


def test_an_icloud_path_is_never_touched_and_never_counts() -> None:
    touched: List[str] = []
    path = "/Users/alex/Library/Mobile Documents/com~apple~CloudDocs/p/x.log"
    assert kinds(replaced(SAMPLER, logs=(path,), log_age=1 * MIN, touched=touched)) == [C.KIND_LONG_SHELL] and touched == []


def kinds(shells) -> List[str]:
    return [item.kind for item in evaluate(StuckInputs(now=NOW, shells=shells))]



def test_the_measured_case_is_described_by_its_own_command_and_judged_by_its_own_log() -> None:
    shells = replaced(SAMPLER, log_age=2 * MIN)
    assert shells is not None and shells[0].text == "/opt/py/Python /private/tmp/zed/sampler.py /private/tmp/zed 72600"
    assert shells[0].command_hash == command_identity(SAMPLER)
    assert kinds(shells) == []


def test_a_program_whose_own_log_went_silent_is_flagged_and_described() -> None:
    shells = replaced(SAMPLER, log_age=40 * MIN)
    items = evaluate(StuckInputs(now=NOW, shells=shells))
    assert [i.kind for i in items] == [C.KIND_LONG_SHELL] and "sampler.py" in items[0].detail


def test_a_program_that_writes_no_file_is_flagged() -> None:
    assert kinds(replaced(SAMPLER, logs=())) == [C.KIND_LONG_SHELL]


def test_exec_tail_follow_is_quiet() -> None:
    assert kinds(replaced("tail -F /var/tmp/zed/x.log")) == []


def test_exec_sleep_is_quiet_until_it_ends_and_then_judged_as_before() -> None:
    assert kinds(replaced("sleep 7200")) == []
    over = timedelta(seconds=3600) + C.TIMER_GRACE + MIN
    assert kinds(replaced("sleep 3600", shell_age=over)) == [C.KIND_LONG_SHELL]



def test_two_programs_running_is_still_flagged_even_with_a_fresh_log() -> None:
    assert kinds(replaced(SAMPLER, children=("curl https://example.test/slow",), log_age=1 * MIN)) == [C.KIND_LONG_SHELL]


def test_a_replaced_program_with_a_follower_child_gets_no_follower_cover() -> None:
    assert kinds(replaced("python3 job.py", children=("tail -F /var/tmp/zed/x.log",))) == [C.KIND_LONG_SHELL]


def test_a_replaced_program_with_a_sleep_child_gets_no_timer() -> None:
    assert kinds(replaced("python3 job.py", children=("sleep 7200",))) == [C.KIND_LONG_SHELL]


def test_a_replaced_program_with_children_is_still_described_by_its_own_command_only() -> None:
    shells = replaced(SAMPLER, children=("curl https://example.test/secret-token-xyz",))
    assert shells is not None and "sampler.py" in shells[0].text and "secret-token-xyz" not in shells[0].text



@pytest.mark.parametrize("command", ["/bin/zsh /tmp/zed/run.sh", "-bash", "/usr/bin/env bash -c sleep_forever", "sh -c 'x'", ""])
def test_a_process_that_is_still_a_shell_or_unreadable_is_judged_as_before(command: str) -> None:
    calls: List[int] = []
    shells = replaced(command, log_age=1 * MIN, calls=calls)
    assert kinds(shells) == [C.KIND_LONG_SHELL] and calls == []
    assert shells is not None and shells[0].text == ""


def test_the_snapshot_marked_shell_is_never_replaced() -> None:
    wrapped = "/bin/zsh -c source /u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'make build' < /dev/null"
    shells = replaced(wrapped, children=("make",), log_age=1 * MIN)
    assert shells is not None and shells[0].text == "make build"



def test_the_written_files_are_read_only_for_a_shell_old_and_quiet_enough_to_be_judged() -> None:
    calls: List[int] = []
    replaced(SAMPLER, shell_age=20 * MIN, calls=calls)
    assert calls == []
    replaced(SAMPLER, shell_age=90 * MIN, calls=calls)
    assert calls == [SHELL]


@pytest.mark.parametrize("path", ["/Volumes/Share/x.log", "/Network/x.log", "/mnt/nas/x.log", "/dev/null", "relative.log", "/tmp/x.log (deleted)", TASK_FILE])
def test_a_written_path_that_is_not_a_plain_local_file_is_never_touched_and_never_counts(path: str) -> None:
    touched: List[str] = []
    assert kinds(replaced(SAMPLER, logs=(path,), log_age=1 * MIN, touched=touched)) == [C.KIND_LONG_SHELL]
    assert touched == []



def test_the_full_command_never_reaches_the_item_or_the_fact() -> None:
    long_command = "/opt/py/Python /private/tmp/zed/sampler.py " + "x" * 400
    shells = replaced(long_command)
    items = evaluate(StuckInputs(now=NOW, shells=shells))
    assert [i.kind for i in items] == [C.KIND_LONG_SHELL]
    assert "x" * 400 not in repr(items) and "x" * 400 not in repr(shells)



def test_a_replaced_program_is_keyed_on_its_command_not_its_process() -> None:
    first = evaluate(StuckInputs(now=NOW, shells=replaced(SAMPLER, pid=21)))[0]
    again = evaluate(StuckInputs(now=NOW, shells=replaced(SAMPLER, pid=33)))[0]
    assert first.identity == again.identity == command_identity(SAMPLER) and first.key == again.key
    other = evaluate(StuckInputs(now=NOW, shells=replaced(SAMPLER + " 1", pid=21)))[0]
    assert other.key != first.key
