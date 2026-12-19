
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.core.stuck import constants as C
from src.core.stuck.detectors import evaluate
from src.core.stuck.facts import ParkedFact, ShellFact, StalledFact, StuckInputs

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
MIN = timedelta(minutes=1)


def shell(**over):
    base = dict(pid=10, start=NOW - 61 * MIN, task_id="t1", text="make build", output_at=NOW - 16 * MIN, owner=None)
    base.update(over)
    return ShellFact(**base)


def kinds(inputs):
    return [item.kind for item in evaluate(inputs)]


def test_long_shell_at_threshold_and_just_under():
    assert kinds(StuckInputs(now=NOW, shells=(shell(),))) == [C.KIND_LONG_SHELL]
    just_young = shell(start=NOW - C.SHELL_MIN_AGE + MIN)
    assert kinds(StuckInputs(now=NOW, shells=(just_young,))) == []
    just_noisy = shell(output_at=NOW - C.SHELL_QUIET + MIN)
    assert kinds(StuckInputs(now=NOW, shells=(just_noisy,))) == []
    exactly = shell(start=NOW - C.SHELL_MIN_AGE, output_at=NOW - C.SHELL_QUIET)
    assert kinds(StuckInputs(now=NOW, shells=(exactly,))) == [C.KIND_LONG_SHELL]


def test_output_growth_resets_the_clock():
    quiet = shell(output_at=NOW - 20 * MIN)
    grew = shell(output_at=NOW - 1 * MIN)
    assert kinds(StuckInputs(now=NOW, shells=(quiet,))) == [C.KIND_LONG_SHELL]
    assert kinds(StuckInputs(now=NOW, shells=(grew,))) == []
    item = evaluate(StuckInputs(now=NOW, shells=(quiet,)))[0]
    assert item.since == NOW - 20 * MIN


def test_unreadable_data_marks_nothing():
    assert evaluate(StuckInputs(now=NOW, shells=None)) == []
    assert kinds(StuckInputs(now=NOW, shells=(shell(output_at=None),))) == []
    assert kinds(StuckInputs(now=NOW, shells=(shell(start=None),))) == []


def test_monitor_shell_is_exempt():
    assert kinds(StuckInputs(now=NOW, shells=(shell(is_monitor=True),))) == []


def test_sleep_loop_under_parked_or_finished_owner():
    loop = shell(text="until ! pgrep -f x; do sleep 5; done", output_at=NOW - 1 * MIN, owner="a1")
    for state in ("parked", "done"):
        got = kinds(StuckInputs(now=NOW, shells=(loop,), owner_state={"a1": state}))
        assert got == [C.KIND_SLEEP_LOOP], state
    assert kinds(StuckInputs(now=NOW, shells=(loop,), owner_state={"a1": "running"})) == []
    assert kinds(StuckInputs(now=NOW, shells=(shell(text=loop.text, output_at=NOW, owner=None),),
                             owner_state={})) == []
    assert kinds(StuckInputs(now=NOW, shells=(loop,), owner_state=None)) == []


def test_sleep_loop_threshold_and_armed_monitor_exemption():
    young = shell(text="while true; do sleep 5; done", start=NOW - C.SLEEP_LOOP_MIN_AGE + MIN, owner="a1",
                  output_at=NOW)
    assert kinds(StuckInputs(now=NOW, shells=(young,), owner_state={"a1": "parked"})) == []
    old = shell(text="while true; do sleep 5; done", start=NOW - C.SLEEP_LOOP_MIN_AGE, owner="a1", output_at=NOW)
    assert kinds(StuckInputs(now=NOW, shells=(old,), owner_state={"a1": "parked"})) == [C.KIND_SLEEP_LOOP]
    assert kinds(StuckInputs(now=NOW, shells=(old,), owner_state={"a1": "parked"},
                             exempt_agents=frozenset({"a1"}))) == []


def test_parked_wait_at_threshold_and_exemption():
    fact = ParkedFact(agent_id="a1", since=NOW - C.PARKED_WAIT, description="deploy", pids=(4,))
    assert kinds(StuckInputs(now=NOW, parked=(fact,))) == [C.KIND_PARKED_WAIT]
    under = ParkedFact(agent_id="a1", since=NOW - C.PARKED_WAIT + MIN, description="deploy")
    assert kinds(StuckInputs(now=NOW, parked=(under,))) == []
    assert kinds(StuckInputs(now=NOW, parked=(fact,), exempt_agents=frozenset({"a1"}))) == []
    assert kinds(StuckInputs(now=NOW, parked=None)) == []


def test_frozen_pane_threshold_and_exemptions():
    base = dict(now=NOW, registry_busy=True, session_monitor=False)
    assert kinds(StuckInputs(pane_unchanged_since=NOW - C.FROZEN_PANE, **base)) == [C.KIND_FROZEN_PANE]
    assert kinds(StuckInputs(pane_unchanged_since=NOW - C.FROZEN_PANE + MIN, **base)) == []
    assert kinds(StuckInputs(now=NOW, registry_busy=False, pane_unchanged_since=NOW - 99 * MIN)) == []
    assert kinds(StuckInputs(now=NOW, registry_busy=None, pane_unchanged_since=NOW - 99 * MIN)) == []
    assert kinds(StuckInputs(pane_unchanged_since=NOW - 99 * MIN, **{**base, "session_monitor": True})) == []


def test_open_tool_call_threshold_and_guards():
    base = dict(now=NOW, registry_busy=True, session_monitor=False)
    assert kinds(StuckInputs(open_tool=("Bash", NOW - C.OPEN_TOOL_CALL), **base)) == [C.KIND_OPEN_TOOL_CALL]
    assert kinds(StuckInputs(open_tool=("Bash", NOW - C.OPEN_TOOL_CALL + MIN), **base)) == []
    assert kinds(StuckInputs(open_tool=("Agent", NOW - 99 * MIN), **base)) == []
    assert kinds(StuckInputs(now=NOW, registry_busy=None, open_tool=("Bash", NOW - 99 * MIN))) == []
    assert kinds(StuckInputs(open_tool=("Bash", NOW - 99 * MIN), **{**base, "session_monitor": True})) == []


def test_codex_silent_turn():
    quiet = dict(pane_unchanged_since=NOW - 99 * MIN)
    assert kinds(StuckInputs(now=NOW, codex_busy=True, codex_output_at=NOW - C.CODEX_SILENT, **quiet)) == [C.KIND_CODEX_SILENT]
    assert kinds(StuckInputs(now=NOW, codex_busy=True, codex_output_at=NOW - C.CODEX_SILENT + MIN, **quiet)) == []
    assert kinds(StuckInputs(now=NOW, codex_busy=False, codex_output_at=NOW - 99 * MIN, **quiet)) == []
    assert kinds(StuckInputs(now=NOW, codex_busy=True, codex_output_at=None, **quiet)) == []


def test_folded_stall_and_leftover_detectors():
    stalled = StalledFact(agent_id="a9", description="build", since=NOW - 20 * MIN)
    leftover = shell(task_id="b7", start=NOW - 11 * MIN, output_at=NOW, owner="a1")
    got = kinds(StuckInputs(now=NOW, stalled=(stalled,), shells=(leftover,), leftover_tasks=frozenset({"b7"})))
    assert sorted(got) == sorted([C.KIND_STALLED_AGENT, C.KIND_LEFTOVER_SHELL])
    assert kinds(StuckInputs(now=NOW, shells=(leftover,), leftover_tasks=None)) == []


def test_one_shell_is_one_item_with_the_strongest_kind():
    both = shell(task_id="b7", text="while true; do sleep 5; done", owner="a1", output_at=NOW - 30 * MIN)
    got = kinds(StuckInputs(now=NOW, shells=(both,), owner_state={"a1": "done"}, leftover_tasks=frozenset({"b7"})))
    assert got == [C.KIND_LEFTOVER_SHELL]


def test_long_lived_session_shape_is_caught():
    loop = shell(pid=21, task_id="b1", text="until ! pgrep -f job; do sleep 5; done", start=NOW - timedelta(hours=8.5),
                 output_at=NOW - timedelta(seconds=5), owner="a1")
    grep = shell(pid=22, task_id="b2", text="ssh host grep -rl needle /srv", start=NOW - timedelta(hours=1.7),
                 output_at=NOW - timedelta(hours=1.7), owner="a2")
    parked = ParkedFact(agent_id="a1", since=NOW - timedelta(hours=8.5), description="session watcher", pids=(21,))
    got = evaluate(StuckInputs(now=NOW, shells=(loop, grep), parked=(parked,),
                               owner_state={"a1": "parked", "a2": "done"}))
    by_kind = {i.kind: i for i in got}
    assert set(by_kind) == {C.KIND_SLEEP_LOOP, C.KIND_LONG_SHELL, C.KIND_PARKED_WAIT}
    assert by_kind[C.KIND_SLEEP_LOOP].pids == (21,)
    assert by_kind[C.KIND_LONG_SHELL].pids == (22,)


def test_owner_allow_list_by_command_pattern():
    quiet = shell(text="rsync -a /big /backup")
    assert kinds(StuckInputs(now=NOW, shells=(quiet,), allow=("rsync*",))) == []
    assert kinds(StuckInputs(now=NOW, shells=(quiet,), allow=("RSYNC",))) == []
    assert kinds(StuckInputs(now=NOW, shells=(quiet,), allow=("scp",))) == [C.KIND_LONG_SHELL]
    parked = ParkedFact(agent_id="a1", since=NOW - 99 * MIN, description="nightly rsync")
    assert kinds(StuckInputs(now=NOW, parked=(parked,), allow=("rsync",))) == []


def test_a_leftover_shell_needs_its_minimum_age():
    young = shell(task_id="b7", start=NOW - C.LEFTOVER_MIN_AGE + MIN, output_at=NOW, owner="a1")
    old = shell(task_id="b7", start=NOW - C.LEFTOVER_MIN_AGE, output_at=NOW, owner="a1")
    assert kinds(StuckInputs(now=NOW, shells=(young,), leftover_tasks=frozenset({"b7"}))) == []
    assert kinds(StuckInputs(now=NOW, shells=(old,), leftover_tasks=frozenset({"b7"}))) == [C.KIND_LEFTOVER_SHELL]


def test_an_unproven_monitor_exemption_stops_the_session_wide_rules():
    base = dict(now=NOW, registry_busy=True, pane_unchanged_since=NOW - 99 * MIN, open_tool=("Bash", NOW - 99 * MIN))
    assert kinds(StuckInputs(session_monitor=None, **base)) == []
    assert sorted(kinds(StuckInputs(session_monitor=False, **base))) == sorted([C.KIND_FROZEN_PANE, C.KIND_OPEN_TOOL_CALL])
    assert StuckInputs(now=NOW).session_monitor is None


import pytest  # noqa: E402


@pytest.mark.parametrize("text", [
    "tail -f /var/log/system.log", "npm run build -- --watch", "nodemon server.js", "watch -n 5 df -h",
    "python3 crawl.py | grep hit", "python3 job.py > run.log 2>&1", "make all | tee build.log", "make all >> build.log",
])
def test_a_shell_whose_output_file_is_quiet_by_design_is_not_a_long_shell(text):
    assert kinds(StuckInputs(now=NOW, shells=(shell(text=text),))) == []


@pytest.mark.parametrize("text", ["make build", "ssh host grep -rl needle /srv 2>&1", "python3 -u job.py", "cargo test 2>&1"])
def test_ordinary_quiet_commands_are_still_long_shells(text):
    assert kinds(StuckInputs(now=NOW, shells=(shell(text=text),))) == [C.KIND_LONG_SHELL]


def test_a_server_shell_is_never_a_long_shell():
    assert kinds(StuckInputs(now=NOW, shells=(shell(text="npm run dev", is_server=True),))) == []


def test_only_a_real_loop_is_a_sleep_loop():
    one_off = shell(text="sleep 5 && echo ok", output_at=NOW, owner="a1")
    loop = shell(text="for i in 1 2 3; do sleep 5; done", output_at=NOW, owner="a1")
    assert kinds(StuckInputs(now=NOW, shells=(one_off,), owner_state={"a1": "parked"})) == []
    assert kinds(StuckInputs(now=NOW, shells=(loop,), owner_state={"a1": "parked"})) == [C.KIND_SLEEP_LOOP]


def test_the_allow_list_covers_a_tool_name():
    base = dict(now=NOW, registry_busy=True, session_monitor=False)
    call = ("mcp__carnivore__crosstalk_wait", NOW - 99 * MIN)
    assert kinds(StuckInputs(open_tool=call, **base)) == [C.KIND_OPEN_TOOL_CALL]
    assert kinds(StuckInputs(open_tool=call, allow=("crosstalk_wait",), **base)) == []


def test_codex_silent_needs_the_screen_to_stand_still_too():
    base = dict(now=NOW, codex_busy=True, codex_output_at=NOW - 20 * MIN)
    assert kinds(StuckInputs(pane_unchanged_since=None, **base)) == []
    assert kinds(StuckInputs(pane_unchanged_since=NOW - 1 * MIN, **base)) == []
    item = evaluate(StuckInputs(pane_unchanged_since=NOW - 17 * MIN, **base))[0]
    assert item.kind == C.KIND_CODEX_SILENT and item.since == NOW - 17 * MIN


def test_the_approved_thresholds_are_pinned():
    assert C.SHELL_MIN_AGE == timedelta(minutes=60) and C.SHELL_QUIET == timedelta(minutes=15)
    assert C.SLEEP_LOOP_MIN_AGE == timedelta(minutes=60) and C.PARKED_WAIT == timedelta(minutes=60)
    assert C.FROZEN_PANE == timedelta(minutes=10) and C.OPEN_TOOL_CALL == timedelta(minutes=30)
    assert C.CODEX_SILENT == timedelta(minutes=15) and C.PROCESS_READ_INTERVAL_SECONDS == 60.0
