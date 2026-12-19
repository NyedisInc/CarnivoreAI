
from datetime import timedelta
from types import SimpleNamespace

from src.core.attention.evidence import (
    FAMILY_CLAUDE,
    REASON_NO_EVIDENCE,
    REASON_SHELL_ONLY,
    STATE_UNKNOWN,
    TIER_TMUX,
)
from src.core.attention.registry_index import registry_for_session
from src.core.attention.resolve import resolve_attention
from src.core.attention.shell_only import FAMILY_SHELL, pane_runs_only_shell
from src.core.background_work.measured import UNREADABLE, ProcessSnapshot

from tests.attention.test_screen_demand_reader import NAME, Rig

PANE_PID = 77


def table(commands):
    return ProcessSnapshot(
        parents={pid: ppid for pid, (ppid, _) in commands.items()},
        commands={pid: cmd for pid, (_, cmd) in commands.items()},
    )


ZSH_ONLY = table({PANE_PID: (1, "-zsh")})
ZSH_RUNS_CLAUDE = table({PANE_PID: (1, "-zsh"), 90: (PANE_PID, "/usr/local/bin/claude --resume x")})


def rig_with(monkeypatch, snapshot):
    from src.core.attention_reader import AttentionEvidenceReader

    rig = Rig(monkeypatch)
    rig.registry = registry_for_session(tmux_name=NAME, index={})
    monkeypatch.setattr(AttentionEvidenceReader, "_process_snapshot", lambda *a: copy_of(snapshot))
    return rig


def copy_of(snapshot):
    return ProcessSnapshot(parents=dict(snapshot.parents), commands=dict(snapshot.commands)) if snapshot.ok else snapshot


def settled_read(rig):
    rig.read()
    return rig.read()


def test_a_zsh_only_pane_is_family_shell_and_answers_no_light(monkeypatch):
    evidence = settled_read(rig_with(monkeypatch, ZSH_ONLY))
    assert evidence.agent_family == FAMILY_SHELL and evidence.shell_only is True
    verdict = resolve_attention(evidence)
    assert (verdict.state, verdict.reason, verdict.tier) == (STATE_UNKNOWN, REASON_SHELL_ONLY, TIER_TMUX)


def test_one_reading_of_a_bare_shell_is_not_enough(monkeypatch):
    evidence = rig_with(monkeypatch, ZSH_ONLY).read()
    assert evidence.agent_family == FAMILY_CLAUDE and evidence.shell_only is True


def test_the_same_reused_table_twice_is_still_one_reading(monkeypatch):
    from src.core.attention_reader import AttentionEvidenceReader

    rig = rig_with(monkeypatch, ZSH_ONLY)
    held = ZSH_ONLY
    monkeypatch.setattr(AttentionEvidenceReader, "_process_snapshot", lambda *a: held)
    rig.read()
    assert rig.read().agent_family == FAMILY_CLAUDE


def test_a_recorded_shell_family_with_a_job_running_keeps_unknown_and_never_claims_no_agent(monkeypatch):
    from src.core.attention_reader import AttentionEvidenceReader

    rig = rig_with(monkeypatch, ZSH_RUNS_CLAUDE)
    identity = {"agent_type": "shell", "agent_family": "shell", "agent_family_source": "launched"}
    monkeypatch.setattr(rig.reader, "_stored_rows", lambda name, epoch, sid: ({}, identity))
    rig.reader._manager._registry.sessions["ses_a"].agent_type = "shell"
    evidence = rig.read()
    assert evidence.agent_family == FAMILY_SHELL and evidence.shell_only is False
    verdict = resolve_attention(evidence)
    assert (verdict.state, verdict.reason) == (STATE_UNKNOWN, REASON_NO_EVIDENCE)
    monkeypatch.setattr(AttentionEvidenceReader, "_process_snapshot", lambda *a: UNREADABLE)
    unmeasured = rig.read()
    assert unmeasured.shell_only is None
    assert resolve_attention(unmeasured).reason == REASON_NO_EVIDENCE


def test_an_unreadable_process_table_keeps_the_ladder_and_unknown(monkeypatch):
    evidence = rig_with(monkeypatch, UNREADABLE).read()
    assert evidence.agent_family == FAMILY_CLAUDE
    assert resolve_attention(evidence).state == STATE_UNKNOWN


def test_a_shell_that_starts_claude_goes_back_through_the_ladder(monkeypatch):
    from src.core.attention_reader import AttentionEvidenceReader

    rig = rig_with(monkeypatch, ZSH_ONLY)
    assert settled_read(rig).agent_family == FAMILY_SHELL
    monkeypatch.setattr(AttentionEvidenceReader, "_process_snapshot", lambda *a: ZSH_RUNS_CLAUDE)
    assert rig.read().agent_family == FAMILY_CLAUDE


def test_pane_runs_only_shell_answers_three_ways():
    assert pane_runs_only_shell(PANE_PID, ZSH_ONLY) is True
    assert pane_runs_only_shell(PANE_PID, ZSH_RUNS_CLAUDE) is False
    assert pane_runs_only_shell(PANE_PID, UNREADABLE) is None
    assert pane_runs_only_shell(None, ZSH_ONLY) is None
    assert pane_runs_only_shell(4242, ZSH_ONLY) is None
    other = table({PANE_PID: (1, "/bin/zsh"), 91: (PANE_PID, "sleep 100")})
    assert pane_runs_only_shell(PANE_PID, other) is False


def test_a_shell_family_pane_showing_a_dialog_still_asks_the_human(monkeypatch):
    from dataclasses import replace

    from src.core.attention.evidence import STATE_NEEDS_USER, PaneVerdict

    evidence = rig_with(monkeypatch, ZSH_ONLY).read()
    asked = replace(evidence, pane=PaneVerdict(permission_dialog=True, question_dialog=False, detail="x"))
    assert resolve_attention(asked).state == STATE_NEEDS_USER



from tests.test_attention_pipeline import SID, Pipeline  # noqa: E402
from tests.test_attention_wiring import no_real_pulls  # noqa: E402,F401


def pipeline_with_table(tmp_path, monkeypatch, current):
    from src.core.attention_reader import AttentionEvidenceReader

    run = Pipeline(tmp_path, monkeypatch, "claude")
    monkeypatch.setattr(AttentionEvidenceReader, "_process_snapshot", lambda *a: copy_of(current[0]))
    return run


def claude_table(pid):
    return table({pid: (1, "-zsh"), pid + 1: (pid, "/usr/local/bin/claude")})


def test_claude_exiting_to_its_shell_after_a_finished_turn_raises_no_edge_unread_or_toast(tmp_path, monkeypatch, no_real_pulls):  # noqa: F811
    import os

    pid = os.getpid()
    current = [claude_table(pid)]
    run = pipeline_with_table(tmp_path, monkeypatch, current)
    run.claude("idle")
    run.tick()
    run.claude("busy")
    run.tick()
    run.claude("idle")
    for _ in range(4):
        run.tick()
    run.manager.unread_writes.clear()
    run.manager.toasts.clear()
    current[0] = table({pid: (1, "-zsh")})
    (run.registry_dir / f"{pid}.json").unlink()
    for _ in range(5):
        observation = run.tick()
    assert (observation.verdict.state, observation.verdict.reason) == (STATE_UNKNOWN, REASON_SHELL_ONLY)
    assert run.manager.unread_writes == [] and run.manager.toasts == []


def test_a_respawn_through_a_shell_moment_leaves_the_startup_quiet_arm_alone(tmp_path, monkeypatch, no_real_pulls):  # noqa: F811
    import os

    pid = os.getpid()
    current = [claude_table(pid)]
    run = pipeline_with_table(tmp_path, monkeypatch, current)
    run.claude("idle")
    run.tick()
    run.tick()
    run.watcher.begin_startup_quiet(SID)
    current[0] = table({pid: (1, "-zsh")})
    for _ in range(30):
        run.tick()
    assert run.watcher._startup_quiet.is_armed(SID) is True


def test_a_shell_only_observation_is_not_an_open_unknown_in_the_state_audit():
    from datetime import datetime, timezone

    from src.core.attention.evidence import AttentionVerdict
    from src.core.state_audit.recorder import StateAudit
    from src.core.state_audit.store import StateAuditStore

    audit = StateAudit(StateAuditStore(lambda: None), submit=lambda fn, *a: None)
    verdict = AttentionVerdict(STATE_UNKNOWN, REASON_SHELL_ONLY, TIER_TMUX)
    audit.observe("ses_1", SimpleNamespace(verdict=verdict, evidence=SimpleNamespace(agent_family="shell"),
                                           observed_at=datetime.now(timezone.utc)))
    assert audit.open_unknowns() == []


def test_an_agent_row_the_watcher_measured_as_shell_only_keeps_its_family_and_its_project_and_hides_only_the_light(tmp_path, monkeypatch):
    from tests.test_read_state_derivation import _manager_with_row_state
    from src.core.attention.evidence import AttentionVerdict

    mgr = _manager_with_row_state(monkeypatch, tmp_path, "idle")
    registry = mgr._attention_watcher.observation_for().evidence.registry
    family_before = mgr._session_info_for("ses1").agent_family
    shell = AttentionVerdict(STATE_UNKNOWN, REASON_SHELL_ONLY, TIER_TMUX)
    mgr._attention_watcher = SimpleNamespace(
        observation_for=lambda *a, **k: SimpleNamespace(verdict=shell, evidence=SimpleNamespace(registry=registry)))
    info = mgr._session_info_for("ses1")
    assert info.agent_family == family_before != FAMILY_SHELL
    assert info.status_source == "shell"
