
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.attention.evidence import FAMILY_CLAUDE
from src.core.attention.registry_record import REG_OK
from src.core.background_work.measured import ProcessSnapshot, UNREADABLE
from src.core.stuck import constants as C
from src.core.stuck import process_facts as pf
from src.core.stuck.monitor import StuckMonitor
from src.core.stuck.pane_watch import PaneWatch
from src.core.subagents.parent_index import CompletionIndex, RecordedEnd
from src.core.subagents.parked_launches import OpenLaunch

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
SNAP_MARK = "/bin/zsh -c source /u/.claude/shell-snapshots/snapshot-zsh-1.sh && eval '%s' < /dev/null"
PATH = Path("/p/u.jsonl")


def snapshot() -> ProcessSnapshot:
    cmds = {7: "claude", 21: SNAP_MARK % "until ! pgrep -f job; do sleep 5; done", 22: SNAP_MARK % "ssh host grep -rl needle /srv",
            23: "npm exec @modelcontextprotocol/server"}
    return ProcessSnapshot(parents={7: 1, 21: 7, 22: 7, 23: 7}, commands=cmds)


class Io:

    def __init__(self):
        self.out = {"/c/tasks/b1.output": NOW - timedelta(seconds=5), "/c/tasks/b2.output": NOW - 1.7 * HOUR}
        self.reads = 0

    def stdout_of(self, pid):
        self.reads += 1
        return {21: "/c/tasks/b1.output", 22: "/c/tasks/b2.output"}.get(pid)

    def start_of(self, pid):
        return NOW - {21: 8.5 * HOUR, 22: 1.7 * HOUR}.get(pid, 0 * HOUR)

    def mtime_of(self, path):
        return self.out.get(path)

    def is_server(self, pid, command, tree):
        return False


@pytest.fixture
def ledgers(monkeypatch):
    launches = [(OpenLaunch("a1", "shell", "b1", NOW - 9 * HOUR, description="session watcher"), False),
                (OpenLaunch("a2", "shell", "b2", NOW - 2 * HOUR, description="session grep"), False)]
    index = CompletionIndex(by_agent_id={
        "a1": RecordedEnd(NOW - 8.4 * HOUR, "completed", parked=True), "a2": RecordedEnd(NOW - 1.6 * HOUR, "completed")})
    state = SimpleNamespace(launches=launches, index=index, statuses={"a1": "done", "a2": "done"})
    monkeypatch.setattr(pf, "conversation_launches", lambda path: state.launches)
    monkeypatch.setattr(pf, "read_completion_index", lambda path: state.index)
    monkeypatch.setattr(pf, "agent_statuses", lambda path, ids, process_started_at=None: state.statuses)
    return state


def quiet_evidence(**over):
    from src.core.background_work.measured import BackgroundMeasure, STATE_NONE

    ev = evidence()
    facts = SimpleNamespace(open_async_agents=0, open_background_tasks=0, open_workflows=0, pending_background_agents=0,
                            queued_reinvoke=False, open_tool_call=None)
    ev.transcript = facts
    ev.subagents = SimpleNamespace(running=0, long_stalled=())
    ev.background_process = BackgroundMeasure(STATE_NONE, 0)
    ev.parked_work, ev.background_open = None, None
    for name, value in over.items():
        setattr(ev, name, value)
    return ev


def evidence(status="busy", family=FAMILY_CLAUDE):
    registry = SimpleNamespace(known=True, status=status, pid=7, verdict=REG_OK, session_uuid="u", record_session_uuid="u",
                               started_at=NOW - 10 * HOUR)
    return SimpleNamespace(registry=registry, agent_family=family, identity=SimpleNamespace(conversation_uuid="u"),
                           transcript=None, subagents=None, background_leftovers=frozenset())


def run(monitor, ev=None, snap=None, at=NOW):
    return monitor.evaluate("ses_1", ev or evidence(), transcript_path=PATH, rollout_path=None,
                            snapshot=snap or snapshot(), now=at)


def test_long_lived_session_shape_is_caught(ledgers):
    items = run(StuckMonitor(io=Io()))
    got = {(i.kind, i.pids) for i in items}
    assert (C.KIND_SLEEP_LOOP, (21,)) in got
    assert (C.KIND_LONG_SHELL, (22,)) in got
    assert (C.KIND_PARKED_WAIT, (21,)) in got
    assert all(i.pids != (23,) for i in items)


def test_unreadable_process_table_marks_the_shells_nothing(ledgers):
    items = run(StuckMonitor(io=Io()), snap=UNREADABLE)
    assert [i.kind for i in items] == [C.KIND_PARKED_WAIT]


def test_unreadable_ledgers_mark_nothing(ledgers):
    ledgers.launches = None
    assert run(StuckMonitor(io=Io())) is None


def test_output_growth_clears_the_long_shell(ledgers):
    io = Io()
    monitor = StuckMonitor(io=io, clock=lambda: 0.0)
    assert any(i.kind == C.KIND_LONG_SHELL for i in run(monitor))
    io.out["/c/tasks/b2.output"] = NOW
    later = StuckMonitor(io=io)
    assert not any(i.kind == C.KIND_LONG_SHELL for i in run(later))


def test_armed_and_persistent_monitor_exempt_the_owner_and_the_session(ledgers):
    ledgers.launches.append((OpenLaunch("a1", "monitor", "m1", NOW - 2 * HOUR, deadline=None), False))
    items = run(StuckMonitor(io=Io()))
    assert not any(i.kind in (C.KIND_SLEEP_LOOP, C.KIND_PARKED_WAIT) for i in items)
    ledgers.launches[-1] = (OpenLaunch("a1", "monitor", "m1", NOW - 2 * HOUR, deadline=NOW - HOUR), False)
    assert any(i.kind == C.KIND_PARKED_WAIT for i in run(StuckMonitor(io=Io())))


def test_a_monitors_own_shell_is_never_judged(ledgers):
    ledgers.launches.append((OpenLaunch("", "monitor", "b2", NOW - 2 * HOUR, deadline=NOW + HOUR), False))
    assert not any(i.kind == C.KIND_LONG_SHELL for i in run(StuckMonitor(io=Io())))


def test_slow_facts_are_read_at_most_once_a_minute(ledgers):
    io, clock = Io(), SimpleNamespace(t=0.0)
    monitor = StuckMonitor(io=io, clock=lambda: clock.t)
    run(monitor)
    first = io.reads
    clock.t = C.PROCESS_READ_INTERVAL_SECONDS - 1
    run(monitor)
    assert io.reads == first
    clock.t = C.PROCESS_READ_INTERVAL_SECONDS + 1
    run(monitor)
    assert io.reads > first


def test_allow_list_clears_by_command(ledgers):
    items = run(StuckMonitor(io=Io(), allow_source=lambda: ("ssh host grep",)))
    assert not any(i.kind == C.KIND_LONG_SHELL for i in items)


def test_frozen_pane_uses_existing_captures_only(ledgers):
    clock = SimpleNamespace(t=0.0)
    monitor = StuckMonitor(io=Io(), clock=lambda: clock.t)
    ledgers.launches = []
    ledgers.index = CompletionIndex()
    ledgers.statuses = {}
    monitor.pane.record("ses_1", "same screen", NOW - timedelta(minutes=11))
    run(monitor, at=NOW - timedelta(minutes=11))
    monitor.pane.record("ses_1", "same screen", NOW - timedelta(minutes=1))
    bare = ProcessSnapshot(parents={7: 1}, commands={7: "claude"})
    clock.t = 100.0
    assert [i.kind for i in run(monitor, ev=quiet_evidence(), snap=bare)] == [C.KIND_FROZEN_PANE]
    monitor.pane.record("ses_1", "new screen", NOW)
    assert run(monitor, ev=quiet_evidence(), snap=bare) == ()
    run(monitor, ev=evidence(status="idle"))
    assert monitor.pane.unchanged_since("ses_1") is None


def test_not_measured_for_a_non_agent_row():
    ev = evidence()
    ev.registry.known = False
    assert run(StuckMonitor(io=Io()), ev=ev) is None


def test_pane_watch_hashes_text_and_forgets():
    watch = PaneWatch()
    watch.record("a", "x", NOW)
    watch.record("a", "x", NOW + timedelta(hours=1))
    assert watch.unchanged_since("a") == NOW
    watch.record("a", None, NOW + timedelta(hours=1))
    assert watch.unchanged_since("a") is None
    watch.record("a", "y", NOW)
    watch.retain([])
    assert watch.unchanged_since("a") is None


def _frozen(monitor, ev, snap=None):
    monitor.pane.record("ses_1", "same screen", NOW - timedelta(minutes=11))
    bare = snap or ProcessSnapshot(parents={7: 1}, commands={7: "claude"})
    return [i.kind for i in (run(monitor, ev=ev, snap=bare) or ())]


def _bare_ledgers(ledgers):
    ledgers.launches, ledgers.index, ledgers.statuses = [], CompletionIndex(), {}


def test_a_busy_claude_at_the_resting_prompt_with_delegated_work_is_not_frozen(ledgers):
    from src.core.background_work.measured import BackgroundMeasure, STATE_RUNNING

    _bare_ledgers(ledgers)
    assert _frozen(StuckMonitor(io=Io()), quiet_evidence()) == [C.KIND_FROZEN_PANE]
    claims = {"open_async_agents": 1}
    for label, ev in (
        ("open agent", quiet_evidence(transcript=SimpleNamespace(**{**vars(quiet_evidence().transcript), **claims}))),
        ("running subagent", quiet_evidence(subagents=SimpleNamespace(running=2, long_stalled=()))),
        ("measured shell", quiet_evidence(background_process=BackgroundMeasure(STATE_RUNNING, 1))),
        ("unmeasured shells", quiet_evidence(background_process=None)),
        ("unmeasured agents", quiet_evidence(subagents=None)),
        ("parked work", quiet_evidence(parked_work=SimpleNamespace(is_live=True))),
    ):
        assert _frozen(StuckMonitor(io=Io()), ev) == [], label


def test_a_resting_prompt_is_never_judged_and_forgets_the_clock():
    watch = PaneWatch()
    watch.record("a", "working on it", NOW - timedelta(minutes=20))
    assert watch.unchanged_since("a") is not None
    watch.record("a", "some output\n\u276f \n", NOW)
    assert watch.unchanged_since("a") is None
    watch.record("b", "\u276f \n", NOW, claude=False)
    assert watch.unchanged_since("b") == NOW


def test_unreadable_ledgers_stop_the_session_wide_rules(ledgers):
    ev = quiet_evidence()
    ev.transcript.open_tool_call = ("Bash", NOW - 2 * HOUR)
    ledgers.launches = None
    monitor = StuckMonitor(io=Io())
    assert _frozen(monitor, ev) == []


def test_a_failed_read_is_not_nothing_stuck(ledgers):
    clock = SimpleNamespace(t=0.0)
    monitor = StuckMonitor(io=Io(), clock=lambda: clock.t)
    first = {i.ident for i in run(monitor)}
    assert any(i.startswith("shell:") for i in first)
    clock.t = C.PROCESS_READ_INTERVAL_SECONDS + 1
    again = run(monitor, snap=UNREADABLE)
    assert {i.ident for i in again if i.ident.startswith("shell:")} == {i for i in first if i.startswith("shell:")}
    clock.t = C.PROCESS_READ_INTERVAL_SECONDS * 2 + C.CARRY_OVER_SECONDS
    gone = run(monitor, snap=UNREADABLE)
    assert not any(i.ident.startswith("shell:") for i in gone)


def test_nothing_measured_is_not_measured_at_all(ledgers):
    ledgers.launches = None
    ev = evidence()
    assert run(StuckMonitor(io=Io()), ev=ev, snap=UNREADABLE) is None


def test_the_process_table_is_fetched_only_for_the_slow_read(ledgers):
    fetched = []
    clock = SimpleNamespace(t=0.0)
    monitor = StuckMonitor(io=Io(), clock=lambda: clock.t)

    def table():
        fetched.append(1)
        return snapshot()

    for step in (0.0, 10.0, 20.0, 70.0):
        clock.t = step
        monitor.evaluate("ses_1", evidence(), transcript_path=PATH, rollout_path=None, snapshot=table, now=NOW)
    assert len(fetched) == 2


def test_a_server_shell_is_not_judged(ledgers):
    io = Io()
    io.is_server = lambda pid, command, tree: pid == 22
    monitor = StuckMonitor(io=io)
    assert not any(i.kind == C.KIND_LONG_SHELL for i in run(monitor))


def _codex_evidence():
    registry = SimpleNamespace(known=False, status=None)
    return SimpleNamespace(registry=registry, agent_family="codex", identity=SimpleNamespace(conversation_uuid="u"))


def test_codex_busy_feeds_the_pane_clock_and_a_moving_screen_clears_it(monkeypatch):
    from src.core.stuck import monitor as mon

    monkeypatch.setattr("src.core.attention.resolve.resolve_attention", lambda ev: SimpleNamespace(state=mon.STATE_BUSY))
    io = Io()
    io.out["/r/rollout.jsonl"] = NOW - 20 * timedelta(minutes=1)
    monitor = StuckMonitor(io=io)
    monitor.pane.record("ses_1", "Working (21m 01s)", NOW - timedelta(minutes=20), claude=False)
    quiet = monitor.evaluate("ses_1", _codex_evidence(), transcript_path=None, rollout_path="/r/rollout.jsonl",
                             snapshot=None, now=NOW)
    assert [i.kind for i in quiet] == [C.KIND_CODEX_SILENT]
    monitor.pane.record("ses_1", "Working (21m 02s)", NOW, claude=False)
    assert monitor.evaluate("ses_1", _codex_evidence(), transcript_path=None, rollout_path="/r/rollout.jsonl",
                            snapshot=None, now=NOW) in ((), None)
