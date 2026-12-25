
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.config.mcp import McpConfig
from src.plugins.taskmanager.public import CPLUG
from src.core.mcp import agent_tool_switches, deprecated_tools, instructions, restored_tools, protocol, tool_families, tools
from src.core.mcp.caller import AgentCaller
from tests.python.cplugs.owner import task_manager_on_unless_stored  # noqa: F401
from tests.python.mcp.test_mcp_endpoint import _call, _hdr, _rpc, env  # noqa: F401

pytestmark = [pytest.mark.real_agent_tool_switches, pytest.mark.real_deprecated_default_off]

PANE = AgentCaller(session_id="ses_a", tmux_name="carnivore_a", current_session_id="ses_a")


@pytest.fixture
def switches(monkeypatch):
    cfg = McpConfig()
    monkeypatch.setattr(agent_tool_switches, "settings", SimpleNamespace(load_auth_config=lambda: SimpleNamespace(mcp=cfg)))
    monkeypatch.setattr(agent_tool_switches, "swarm_switch", SimpleNamespace(is_on=lambda: True))
    return cfg


TASK_MANAGER_FAMILY = ("task_manager_",)


def _names(caller=PANE) -> set:
    return {d["name"] for d in tools.tool_definitions(caller)}


def test_a_config_with_neither_key_reads_task_manager_off_and_swarm_on(tmp_path) -> None:
    from src.config.auth_loader import load

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"mcp": {"enabled": True}}))
    block = load(cfg, totp_secret="x", jwt_secret="y").mcp
    assert (block.agent_huddle_tools, block.agent_swarm_tools, block.agent_app_settings_tools) == (False, True, True)
    assert agent_tool_switches.DEFAULTS == agent_tool_switches.AgentToolSwitches(huddle=False, swarm=True, app_settings=True)


def test_task_manager_off_by_default_hides_task_manager_tools_while_keeping_swarm_tools(switches) -> None:
    off = _names()
    assert not any(n.startswith(TASK_MANAGER_FAMILY) for n in off)
    expected_swarm = {n for n in _names(caller=None) if n.startswith("swarm_") and n not in tool_families.SWARM_SWITCH_TOOLS}
    expected_swarm -= deprecated_tools.DEPRECATED | restored_tools.RESTORED_OFF
    assert len(expected_swarm) >= 42 and expected_swarm <= off
    assert "sessions_list" in off
    switches.agent_huddle_tools = True
    names = _names()
    assert any(n.startswith(TASK_MANAGER_FAMILY) for n in names)


def test_huddle_on_lists_every_huddle_tool(switches) -> None:
    switches.agent_huddle_tools = True
    huddle_tools = set(CPLUG.manifest.surfaces.mcp_tools)
    huddle_tools -= deprecated_tools.DEPRECATED | restored_tools.RESTORED_OFF
    assert huddle_tools and huddle_tools <= _names()


def test_swarm_off_hides_every_swarm_tool(switches) -> None:
    switches.agent_huddle_tools = True
    switches.agent_swarm_tools = False
    names = _names()
    assert not any(n.startswith("swarm_") and n not in tool_families.SWARM_SWITCH_TOOLS for n in names)
    assert any(n.startswith(TASK_MANAGER_FAMILY) for n in names) and "crosstalk_send" in names


def test_an_owner_listing_is_never_filtered(switches) -> None:
    switches.agent_swarm_tools = False
    names = _names(caller=None)
    assert any(n.startswith(TASK_MANAGER_FAMILY) for n in names) and any(n.startswith("swarm_") for n in names)


def test_a_called_huddle_tool_is_refused_with_the_owner_reason(env, switches) -> None:  # noqa: F811
    client, mgr, _cfg = env
    switches.agent_huddle_tools = False
    result = _call(client, mgr, "task_manager_tasks_list", {})
    assert result["isError"] is True
    assert "owner turned task manager tools off" in result["content"][0]["text"]


def test_a_called_swarm_tool_is_refused_when_swarm_is_off(env, switches) -> None:  # noqa: F811
    client, mgr, _cfg = env
    switches.agent_swarm_tools = False
    result = _call(client, mgr, "swarm_roster", {})
    assert result["isError"] is True
    assert "owner turned swarm tools off" in result["content"][0]["text"]


def test_tools_list_over_the_wire_follows_the_switch(env, switches) -> None:  # noqa: F811
    client, mgr, _cfg = env
    listed = lambda: {t["name"] for t in client.post("/mcp", json=_rpc("tools/list"), headers=_hdr(mgr)).json()["result"]["tools"]}  # noqa: E731
    switches.agent_huddle_tools = False
    assert "task_manager_tasks_list" not in listed()
    switches.agent_huddle_tools = True
    assert "task_manager_tasks_list" in listed()


def test_the_guide_follows_both_switches(switches) -> None:
    switches.agent_huddle_tools = False
    off = instructions.guide(PANE, channel=True)
    assert "huddle" not in off.lower() and "task_manager_guide" not in off
    switches.agent_huddle_tools = True
    on = instructions.guide(PANE, channel=True)
    assert "task_manager_guide" in on and on.startswith("CHANNEL EVENTS")
    switches.agent_swarm_tools = False
    assert "swarm" not in instructions.guide(PANE).lower()
    assert len(on) <= instructions.MAX_CHARS


def test_a_toggle_changes_the_fingerprint_so_connected_clients_refresh(switches) -> None:
    switches.agent_huddle_tools = False
    before = protocol.tool_fingerprint(PANE)
    switches.agent_huddle_tools = True
    after = protocol.tool_fingerprint(PANE)
    assert before != after
    switches.agent_huddle_tools = False
    assert protocol.tool_fingerprint(PANE) == before


def test_the_route_reads_and_writes_through_the_config_writer_and_needs_the_owner(env, monkeypatch, tmp_path) -> None:  # noqa: F811
    from src.api import mcp_admin_routes
    from src.api.auth import require_auth
    from src.core import config_writer
    from src.main import app

    client, mgr, _cfg = env
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text('{"mcp": {"channels": true}}')
    monkeypatch.setattr(mcp_admin_routes, "settings", SimpleNamespace(
        auth_config_file=str(cfg_file), drop_auth_config_cache=lambda: None, port=8123,
        load_auth_config=lambda: SimpleNamespace(mcp=McpConfig())))
    monkeypatch.setattr(agent_tool_switches, "settings", SimpleNamespace(
        load_auth_config=lambda: SimpleNamespace(mcp=McpConfig(**json.loads(cfg_file.read_text())["mcp"]))))
    monkeypatch.setattr(agent_tool_switches, "swarm_switch", SimpleNamespace(is_on=lambda: True))
    commits: list = []
    real_commit = config_writer.commit
    monkeypatch.setattr(config_writer, "commit", lambda path, mutate: commits.append(path) or real_commit(path, mutate))
    passes: list = []

    async def fake_pass(the_app):
        passes.append(the_app)

    monkeypatch.setattr(mcp_admin_routes, "run_required_pass", fake_pass)
    assert client.get("/api/v1/mcp-admin/agent-tools", headers=_hdr(mgr)).status_code == 401
    app.dependency_overrides[require_auth] = lambda: {"sub": "owner"}
    try:
        assert client.get("/api/v1/mcp-admin/agent-tools").json() == {"huddle": False, "swarm": True, "app_settings": True}
        r = client.put("/api/v1/mcp-admin/agent-tools", json={"task_manager": True})
        assert r.json() == {"huddle": True, "swarm": True, "app_settings": True}
        r = client.put("/api/v1/mcp-admin/agent-tools", json={"swarm": False})
        assert r.json() == {"huddle": True, "swarm": False, "app_settings": True}
        r = client.put("/api/v1/mcp-admin/agent-tools", json={"app_settings": True})
        assert r.json() == {"huddle": True, "swarm": False, "app_settings": True}
        assert client.put("/api/v1/mcp-admin/agent-tools", json={}).status_code == 422
        status = client.get("/api/v1/mcp-admin").json()
        assert (status["agent_huddle_tools"], status["agent_swarm_tools"], status["agent_app_settings_tools"]) == (True, False, True)
    finally:
        app.dependency_overrides.pop(require_auth, None)
    assert json.loads(cfg_file.read_text())["mcp"] == {"channels": True, "agent_huddle_tools": True, "agent_swarm_tools": False, "agent_app_settings_tools": True}
    assert len(commits) == 3 and len(passes) == 1
