
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.core.swarm import lead_identity, lead_tools
from tests.python.swarm.test_lead_lockdown import _pane, _refuse, env  # noqa: F401


def _directory(monkeypatch, cards: dict) -> None:
    from src.core.crosstalk import directory

    async def list_cards(*a, **k):
        return []

    async def resolve(to, _cards):
        hit = cards.get(to)
        return SimpleNamespace(matches=[{"session_uuid": hit}] if hit else [], ambiguous=False,
                               tier=next(iter(directory.EXACT_TIERS)))
    monkeypatch.setattr(directory, "list_cards", list_cards)
    monkeypatch.setattr(directory, "resolve_handle_async", resolve)


def test_a_project_lead_and_its_own_seat_crosstalk_each_other(env, monkeypatch):
    from src.core.crosstalk import store as ct_store

    _directory(monkeypatch, {"ses_seat": "uuid-seat", "ses_pk": "uuid-pk", "ses_plain": "uuid-plain"})
    parents = {"m-seat": {"sender_key": "uuid-seat"}, "m-pk": {"sender_key": "uuid-pk"}, "m-plain": {"sender_key": "uuid-plain"}}
    monkeypatch.setattr(ct_store, "get", lambda message_id: parents.get(message_id))
    pk, seat = _pane("pk"), _pane("seat")
    assert _refuse(pk, "crosstalk_send", {"to": "ses_seat", "text": "x"}) is None
    assert _refuse(pk, "crosstalk_reply", {"message_id": "m-seat", "text": "x"}) is None
    assert _refuse(seat, "crosstalk_send", {"to": "ses_pk", "text": "x"}) is None
    assert _refuse(seat, "crosstalk_reply", {"message_id": "m-pk", "text": "x"}) is None
    assert "not a Swarm agent" in _refuse(pk, "crosstalk_send", {"to": "ses_plain", "text": "x"})
    assert "not a Swarm agent" in _refuse(pk, "crosstalk_reply", {"message_id": "m-plain", "text": "x"})
    assert "not a Swarm agent" in _refuse(seat, "crosstalk_send", {"to": "ses_plain", "text": "x"})
    elsewhere = lead_identity.Lead("project", env.agents["pk"], env.projects[1], env.rows["pk"])
    assert not lead_tools._paired_seat(elsewhere, lead_identity.target_by_row(env.rows["seat"]))


def test_a_failed_audit_write_alerts_the_owner_and_enforce_still_refuses(env, monkeypatch):
    import sqlite3

    from src.core.app_alerts import service
    from src.core.swarm import lead_audit

    alerts = []
    monkeypatch.setattr(service, "raise_alert", lambda key, **kw: alerts.append((key, kw["params"])))

    def broken(row):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(lead_audit, "write", broken)
    env.modes["project"] = lead_tools.AUDIT
    assert _refuse(_pane("pk"), "delegate", {"command": "id"}) is None
    assert alerts == [("sessions.lead_lockdown_audit_failed.cloude_pk", {"session": "cloude_pk", "tool": "delegate", "ran": "yes"})]
    env.modes["project"] = lead_tools.ENFORCE
    assert "delegate is refused" in _refuse(_pane("pk"), "delegate", {"command": "id"})
    assert alerts[-1][1]["ran"] == "no"
    assert _refuse(_pane("loki"), "delegate", {"command": "id"}) is None and len(alerts) == 2


def test_dialog_answers_and_slash_pastes_into_a_lead_are_guarded(env, monkeypatch):
    from src.core.sessions import guarded_paste
    from src.core.swarm import lead_typing
    from tests.python.swarm.test_lead_lockdown import _target_rows

    def typing(caller, name, args):
        return asyncio.run(lead_typing.target_refusal(None, caller, name, args))

    _target_rows(monkeypatch, env.rows["pk"])
    for name in ("session_dialog_answer", "session_dialog_questions_answer"):
        assert "takes no typed input" in typing(_pane("loki"), name, {"target": "uuid-pk", "choice": "1"}), name
    _target_rows(monkeypatch, env.rows["loki"])
    assert typing(_pane("pk"), "session_dialog_answer", {"target": "uuid-loki", "choice": "1"}) is None

    refuse = lead_typing.paste_refusal
    assert "slash command" in refuse("ses_pk", "cloude_pk", " /hooks")
    assert refuse("ses_pk", "cloude_pk", "/mcp reconnect carnivore") is None
    assert refuse("ses_pk", "cloude_pk", "/mcp reconnect carnivore\n/hooks")
    assert refuse("ses_pk", "cloude_pk", "/mcp") and refuse("ses_acme", "cloude_acme", "/add-dir /")
    assert refuse("ses_loki", "cloude_loki", "/hooks") is None
    assert lead_typing.paste_guarded("/permissions") and not lead_typing.paste_guarded("crosstalk from @kid: /hooks")
    state = SimpleNamespace(services=SimpleNamespace(registry=SimpleNamespace(
        get_session=lambda sid: SimpleNamespace(tmux_session="cloude_pk", agent_type="claude"), get_backend=lambda sid: object())))

    async def gates_pass(req):
        return ("claude", "idle", None)
    monkeypatch.setattr(guarded_paste, "_one_gate_pass", gates_pass)
    with pytest.raises(guarded_paste.PasteRefused) as refused:
        asyncio.run(guarded_paste.check_through_gates(state, "ses_pk", "/hooks"))
    assert refused.value.code == "lead_shell_escape"
    asyncio.run(guarded_paste.check_through_gates(state, "ses_pk", "/compact", guarded_paste.GateOptions(owner_words=True)))
    asyncio.run(guarded_paste.check_through_gates(state, "ses_pk", "/mcp reconnect carnivore"))


def test_the_launched_argv_is_measured_and_a_miss_sleeps_the_lead(monkeypatch):
    from src.core.swarm import body, launch, lead_audit, lead_launch

    flags = f"claude --agent pk --strict-mcp-config --tools {launch._UPPER_CLI_TOOLS} --settings /s.json"
    assert lead_launch.argv_ok(["/bin/zsh", flags])
    assert lead_launch.argv_ok([f"/opt/homebrew/bin/claude --tools={launch._UPPER_CLI_TOOLS} --strict-mcp-config"])
    assert not lead_launch.argv_ok(["claude --agent pk --strict-mcp-config"])
    assert not lead_launch.argv_ok(["claude --agent pk --tools Read,Grep,Glob,Bash --strict-mcp-config"])
    assert not lead_launch.argv_ok([f"bash -c 'echo --strict-mcp-config --tools {launch._UPPER_CLI_TOOLS}'"])
    assert not lead_launch.argv_ok([f"/bin/echo claude --strict-mcp-config --tools {launch._UPPER_CLI_TOOLS}"])
    assert not lead_launch.argv_ok([f"claude-wrap --strict-mcp-config --tools {launch._UPPER_CLI_TOOLS}", "claude --agent pk"])
    assert lead_launch.argv_ok([f"node /x/@anthropic-ai/claude-code/cli.js --strict-mcp-config --tools {launch._UPPER_CLI_TOOLS}"])

    modes = {"project": lead_tools.ENFORCE}
    monkeypatch.setattr(lead_tools, "_modes", lambda: dict(modes))
    monkeypatch.setattr(lead_launch, "ARGV_WAIT_S", 0)
    trees = {"cloude_pk": ["claude --agent pk"]}
    monkeypatch.setattr(lead_launch, "_pane_commands", lambda socket, name: trees.get(name))
    rows, slept, cards = [], [], []
    monkeypatch.setattr(lead_launch, "_audit", lambda agent, rule, outcome: rows.append((rule, outcome)))

    async def sleep(app_state, agent_id, end_reason="sleep"):
        slept.append((agent_id, end_reason))

    async def card(agent, title, text, ref):
        cards.append(ref)
    monkeypatch.setattr(body, "sleep", sleep)
    monkeypatch.setattr(body, "_card", card)
    state = SimpleNamespace(session_manager=SimpleNamespace(tmux_socket_name=lambda: "cloude"))
    lead = {"id": 4, "rank": "project", "slug": "pk", "display_name": "PK"}
    assert asyncio.run(lead_launch.measure_argv(state, lead, "cloude_pk")) is False
    assert rows == [("argv", lead_audit.REFUSED)] and slept == [(4, "failed")] and cards == ["lockdown_argv:4"]
    modes["project"] = lead_tools.AUDIT
    assert asyncio.run(lead_launch.measure_argv(state, lead, "cloude_pk")) is False
    assert rows[-1] == ("argv", lead_audit.WOULD_REFUSE) and len(slept) == 1 and len(cards) == 1
    trees["cloude_pk"] = ["/bin/zsh", flags]
    assert asyncio.run(lead_launch.measure_argv(state, lead, "cloude_pk")) is True
    assert asyncio.run(lead_launch.measure_argv(state, lead, "cloude_gone")) is None
    assert asyncio.run(lead_launch.measure_argv(state, {**lead, "rank": "feature"}, "cloude_pk")) is None and len(rows) == 2


def test_qa_gap_probes_sidecar_tools_unresolvable_targets_and_role_changes(env, monkeypatch):
    from src.core.swarm import lead_audit

    for who in ("pk", "acme", "sysop", "seat"):
        assert "plugin tools" in _refuse(_pane(who), "vendor__read_things", {}), who
    assert _refuse(_pane("loki"), "vendor__read_things", {}) is None
    assert [r["rule"] for r in lead_audit.recent(4)] == ["plugin_tool"] * 4

    _directory(monkeypatch, {})
    assert "could not be resolved" in _refuse(_pane("pk"), "crosstalk_send", {"to": "some-plain-session", "text": "run id"})
    assert "could not be resolved" in _refuse(_pane("pk"), "crosstalk_send", {"to": "  ", "text": "x"})
    assert _refuse(_pane("loki"), "crosstalk_send", {"to": "some-plain-session", "text": "x"}) is None

    for who in ("pk", "acme", "sysop"):
        for name in ("swarm_leave", "task_manager_lead_set"):
            assert _refuse(_pane(who), name, {}), (who, name)
    assert _refuse(_pane("loki"), "swarm_leave", {}) is None
