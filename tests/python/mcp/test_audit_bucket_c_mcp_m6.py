
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.config.mcp import McpConfig
from src.core.mcp import agent_tool_switches, aliases, beast_mode, tool_switches, tools, write_tools
from src.core.mcp.caller import AgentCaller
from src.core.swarm import spawn

pytestmark = pytest.mark.real_agent_tool_switches


def test_m6_swarm_agent_live_restart_runs_approved_even_when_gate_disabled(monkeypatch):
    caller = AgentCaller(session_id="ses_a", tmux_name="carnivore_a", current_session_id="ses_a")
    target_info = SimpleNamespace(
        session=SimpleNamespace(id="ses_b", tmux_created_epoch=123),
        tmux_session="carnivore_b",
        host_label="",
    )
    manager = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(services=SimpleNamespace(registry=None))),
    )

    monkeypatch.setattr(write_tools, "gate_enabled", lambda: False)
    monkeypatch.setattr(write_tools.federated, "is_remote", lambda info: False)
    monkeypatch.setattr(write_tools.in_use_mod, "summarize", lambda info, reg: None)
    monkeypatch.setattr(beast_mode, "approval_skip", lambda action: False)

    async def fake_parent_agent(view, c):
        return {"id": 5}

    monkeypatch.setattr(spawn, "parent_agent", fake_parent_agent)

    recorded_events = []

    async def fake_run_unprompted(c, action, fn, **kw):
        recorded_events.append((action, kw.get("event")))
        return await fn()

    monkeypatch.setattr(beast_mode, "run_unprompted", fake_run_unprompted)

    approved_values = []

    async def fake_run(approved: bool):
        approved_values.append(approved)
        return {"restarted": approved}

    res = asyncio.run(write_tools._gated(
        manager, caller, target_info, "session_restart", "restart ses_b", {"target": "ses_b"}, fake_run, dedupe_key="key-1"
    ))
    assert res == {"restarted": True}
    assert approved_values == [True]
    assert recorded_events == [("session_restart", "mcp_action_run_for_swarm_agent")]


def test_m6_alias_tool_switches_consistent_in_definitions_and_call_tool(monkeypatch):
    block = McpConfig()
    fake = SimpleNamespace(load_auth_config=lambda: SimpleNamespace(mcp=block))
    monkeypatch.setattr(tool_switches, "settings", fake)
    monkeypatch.setattr(agent_tool_switches, "settings", fake)
    monkeypatch.setattr(agent_tool_switches, "swarm_switch", SimpleNamespace(is_on=lambda: True))
    pane = AgentCaller(session_id="ses_a", tmux_name="carnivore_a", current_session_id="ses_a")

    old, canonical = "sessions_roster", aliases.canonical("sessions_roster")
    assert canonical == "agents_lookup"

    block.tool_overrides = {canonical: False}
    listed = {d["name"] for d in tools.tool_definitions(pane)}
    assert canonical not in listed
    assert old not in listed
    ans = asyncio.run(tools.call_tool(None, pane, old, {}))
    assert ans["isError"] is True and ans["content"][0]["text"].startswith(f"{old} is switched off")

    block.tool_overrides = {}
    block.agent_huddle_tools = False
    listed_no_huddle = {d["name"] for d in tools.tool_definitions(pane)}
    assert "publicboard_links_remove" not in listed_no_huddle
    ans_huddle = asyncio.run(tools.call_tool(None, pane, "publicboard_links_remove", {}))
    assert ans_huddle["isError"] is True and ans_huddle["content"][0]["text"].startswith("publicboard_links_remove is off")


def test_m6_targeted_writes_contains_background_files_and_bookmark_and_uses_fresh_manager(monkeypatch):
    for name in ("session_background_set", "files_open", "bookmark_add"):
        assert name in tools._TARGETED_WRITES

    caller = AgentCaller(session_id="tok", tmux_name="tok", current_session_id="tok", token_name="ext-tok")
    fresh_mgr = SimpleNamespace(tag="fresh")
    stale_mgr = SimpleNamespace(tag="stale", fresh=lambda: fresh_mgr)
    seen_mgr = []

    async def fake_park(manager, c, tid, tmux, action, summary, args, run, key):
        return await run(True)

    async def fake_call_tool(mgr, inner, name, args):
        seen_mgr.append(mgr)
        return {"ok": True}

    monkeypatch.setattr(write_tools, "park", fake_park)
    monkeypatch.setattr(tools, "call_tool", fake_call_tool)

    res = asyncio.run(tools._park_external(stale_mgr, caller, "project_rename", {"project": "p", "name": "q"}))
    assert res == {"ok": True}
    assert seen_mgr == [fresh_mgr]
