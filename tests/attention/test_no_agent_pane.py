
from src.core.attention.evidence import FAMILY_CLAUDE, REASON_NO_AGENT, STATE_UNKNOWN, TIER_TMUX
from src.core.attention.resolve import resolve_attention
from src.core.attention.shell_only import FAMILY_SHELL, is_agent_process, panes_run_no_agent
from src.core.background_work.measured import UNREADABLE
from src.core.session_status_map import StatusMap

from tests.attention.test_screen_demand_reader import NAME
from tests.attention.test_shell_only_pane import PANE_PID, ZSH_ONLY, rig_with, settled_read, table

RECEIVER = table({
    PANE_PID: (1, "-zsh"),
    80: (PANE_PID, "zsh -c source /x/wrap.sh uv run python3 -m receiver receive"),
    81: (80, "uv run python3 -m receiver receive"),
    82: (81, "/x/.venv/bin/python3 -m receiver receive"),
})
SIGNAL_FIRE = table({
    PANE_PID: (1, "-zsh"),
    80: (PANE_PID, "tail -f /x/db.log"),
    81: (PANE_PID, "zsh -c source /x/wrap.sh op run -- ./api | tee app.log"),
    82: (81, "op run -- ./api"),
    83: (81, "tee app.log"),
})
CLAUDE_UNDER_ZSH_C = table({
    PANE_PID: (1, "-zsh"), 80: (PANE_PID, "zsh -c source /x/wrap.sh"),
    81: (80, "/Users/x/.local/bin/claude --resume abc"),
})
OTHER_PANE = 78


def with_panes(rig, monkeypatch, panes):
    rig.reader._manager._build_tmux_status_map = lambda: StatusMap(
        {NAME: {"status": "running", "pid": panes[0], "pane_pids": panes, "created_at_epoch": 1}},
        complete=True, socket="cloude-test")
    return rig


def assert_no_light(evidence):
    assert evidence.agent_family == FAMILY_SHELL and evidence.no_agent is True
    verdict = resolve_attention(evidence)
    assert (verdict.state, verdict.reason, verdict.tier) == (STATE_UNKNOWN, REASON_NO_AGENT, TIER_TMUX)


def test_receiver_shape_gives_no_light(monkeypatch):
    assert_no_light(settled_read(rig_with(monkeypatch, RECEIVER)))


def test_signal_fire_shape_gives_no_light(monkeypatch):
    assert_no_light(settled_read(rig_with(monkeypatch, SIGNAL_FIRE)))


def test_one_reading_is_not_enough_for_a_program_pane(monkeypatch):
    evidence = rig_with(monkeypatch, SIGNAL_FIRE).read()
    assert evidence.agent_family == FAMILY_CLAUDE


def test_a_claude_under_zsh_c_keeps_the_ladder(monkeypatch):
    evidence = settled_read(rig_with(monkeypatch, CLAUDE_UNDER_ZSH_C))
    assert evidence.agent_family == FAMILY_CLAUDE and evidence.no_agent is False


def test_a_claude_in_one_of_two_panes_keeps_the_ladder(monkeypatch):
    both = table({
        PANE_PID: (1, "-zsh"), 80: (PANE_PID, "tail -f /x/db.log"),
        OTHER_PANE: (1, "-zsh"), 90: (OTHER_PANE, "zsh -c source /x/wrap.sh"),
        91: (90, "/Users/x/.local/bin/claude --resume abc"),
    })
    rig = with_panes(rig_with(monkeypatch, both), monkeypatch, [PANE_PID, OTHER_PANE])
    evidence = settled_read(rig)
    assert evidence.agent_family == FAMILY_CLAUDE and evidence.no_agent is False


def test_two_panes_with_no_agent_in_either_give_no_light(monkeypatch):
    both = table({PANE_PID: (1, "-zsh"), 80: (PANE_PID, "tail -f x.log"), OTHER_PANE: (1, "-zsh")})
    assert_no_light(settled_read(with_panes(rig_with(monkeypatch, both), monkeypatch, [PANE_PID, OTHER_PANE])))


def test_codex_node_claude_and_a_manifest_cli_keep_the_ladder(monkeypatch):
    for command in ("/opt/bin/codex --yolo", "node /x/bin/codex", "node /x/lib/claude --resume a",
                    "node /x/node_modules/@anthropic-ai/claude-code/cli.js", "/x/.local/share/claude/versions/2.1.266 --x",
                    "node /x/bin/gemini --yolo", "/Users/x/.local/bin/agy --model m"):
        snap = table({PANE_PID: (1, "-zsh"), 80: (PANE_PID, "zsh -c wrap"), 81: (80, command)})
        assert is_agent_process(command), command
        assert settled_read(rig_with(monkeypatch, snap)).agent_family == FAMILY_CLAUDE, command


def test_an_unreadable_table_keeps_unknown_and_the_ladder(monkeypatch):
    evidence = settled_read(rig_with(monkeypatch, UNREADABLE))
    assert evidence.agent_family == FAMILY_CLAUDE and evidence.no_agent is None


def test_a_launched_recorded_family_is_never_affected(monkeypatch):
    rig = rig_with(monkeypatch, SIGNAL_FIRE)
    identity = {"agent_type": "claude", "agent_family": "claude", "agent_family_source": "launched"}
    monkeypatch.setattr(rig.reader, "_stored_rows", lambda name, epoch, sid: ({}, identity))
    evidence = settled_read(rig)
    assert evidence.agent_family == FAMILY_CLAUDE and evidence.no_agent is None


def test_a_program_pane_that_starts_claude_goes_back_through_the_ladder(monkeypatch):
    from src.core.attention_reader import AttentionEvidenceReader

    rig = rig_with(monkeypatch, SIGNAL_FIRE)
    assert settled_read(rig).agent_family == FAMILY_SHELL
    monkeypatch.setattr(AttentionEvidenceReader, "_process_snapshot", lambda *a: CLAUDE_UNDER_ZSH_C)
    assert rig.read().agent_family == FAMILY_CLAUDE


def test_panes_run_no_agent_answers_three_ways():
    assert panes_run_no_agent([PANE_PID], SIGNAL_FIRE) is True
    assert panes_run_no_agent([PANE_PID], CLAUDE_UNDER_ZSH_C) is False
    assert panes_run_no_agent([PANE_PID], UNREADABLE) is None
    assert panes_run_no_agent([PANE_PID, 4242], SIGNAL_FIRE) is None
    assert panes_run_no_agent([], SIGNAL_FIRE) is None and panes_run_no_agent([None], SIGNAL_FIRE) is None


def test_the_pane_listing_carries_every_panes_pid():
    from src.core.tmux_transport.pane_listing import PANE_LISTING_FORMAT, parse_pane_listing  # noqa: F401

    def line(pid, pane):
        return f"0|{pid}|1|{pane}|2|80|24|1|1|1|3|a|zsh|/p"

    rows, _ = parse_pane_listing(line(4, "%1") + "\n" + line(9, "%2") + "\n")
    assert len(rows) == 1 and rows[0]["pid"] == 4 and rows[0]["pane_pids"] == [4, 9]


def test_a_no_agent_observation_is_not_an_open_unknown_and_lists_as_a_shell():
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from src.core.attention.evidence import AttentionVerdict
    from src.core.state_audit.recorder import StateAudit
    from src.core.state_audit.store import StateAuditStore

    audit = StateAudit(StateAuditStore(lambda: None), submit=lambda fn, *a: None)
    verdict = AttentionVerdict(STATE_UNKNOWN, REASON_NO_AGENT, TIER_TMUX)
    audit.observe("ses_1", SimpleNamespace(verdict=verdict, evidence=SimpleNamespace(agent_family="shell"),
                                           observed_at=datetime.now(timezone.utc)))
    assert audit.open_unknowns() == []


ODD_LINE = table({PANE_PID: (1, "-zsh"), 80: (PANE_PID, "/x/odd/runner --serve")})


def with_record(rig, registry):
    rig.registry = registry
    return rig


def test_a_live_claude_record_whose_process_line_matches_no_marker_keeps_the_ladder(monkeypatch):
    from tests.attention.test_screen_demand import record

    evidence = settled_read(with_record(rig_with(monkeypatch, ODD_LINE), record("idle")))
    assert evidence.agent_family == FAMILY_CLAUDE and evidence.no_agent is None and evidence.shell_only is None
    assert resolve_attention(evidence).reason != REASON_NO_AGENT


def test_a_live_record_keeps_the_ladder_for_a_bare_shell_table_too(monkeypatch):
    from tests.attention.test_screen_demand import record

    evidence = settled_read(with_record(rig_with(monkeypatch, ZSH_ONLY), record("idle")))
    assert evidence.agent_family == FAMILY_CLAUDE and evidence.shell_only is None


def test_a_dead_record_and_a_programs_only_pane_still_give_no_light(monkeypatch):
    from src.core.attention.registry_record import REG_STALE, _empty_record

    stale = _empty_record(REG_STALE, "record is about a dead pid")
    assert_no_light(settled_read(with_record(rig_with(monkeypatch, SIGNAL_FIRE), stale)))


def test_claude_exiting_to_its_shell_gives_no_light_once_its_record_is_gone_or_dead(monkeypatch):
    from src.core.attention.registry_record import REG_ABSENT, REG_STALE, _empty_record
    from tests.attention.test_screen_demand import record

    rig = with_record(rig_with(monkeypatch, ZSH_ONLY), record("idle"))
    assert settled_read(rig).agent_family == FAMILY_CLAUDE
    for gone in (_empty_record(REG_STALE, "dead pid"), _empty_record(REG_ABSENT, "")):
        evidence = settled_read(with_record(rig_with(monkeypatch, ZSH_ONLY), gone))
        assert evidence.agent_family == FAMILY_SHELL and evidence.shell_only is True
