
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.api import mcp_tool_routes
from src.config.mcp import McpConfig
from src.core.mcp import agent_tool_switches, deprecated_tools, restored_tools, tool_counts, tool_groups, tool_switches, tools
from src.core.mcp.caller import AgentCaller

pytestmark = pytest.mark.real_deprecated_default_off

PANE = AgentCaller(session_id="ses_a", tmux_name="carnivore_a", current_session_id="ses_a")
OLD = "session_interrupt"
RESTORED = "session_rename"
OWNER_ON = ("session_group_move", "session_group_create", "session_group_rename", "session_group_color_set", "session_pin", "session_unpin")
LIVE = "sessions_list"


@pytest.fixture
def cfg(monkeypatch):
    block = McpConfig()
    fake = SimpleNamespace(load_auth_config=lambda: SimpleNamespace(mcp=block))
    monkeypatch.setattr(tool_switches, "settings", fake)
    monkeypatch.setattr(agent_tool_switches, "settings", fake)
    return block


def _listed(caller=PANE) -> set:
    return {d["name"] for d in tools.tool_definitions(caller)}


def test_a_deprecated_tool_is_off_by_default_absent_for_an_agent_and_back_when_switched_on(cfg) -> None:
    assert OLD in deprecated_tools.DEPRECATED and OLD in tools.tool_names()
    assert not tool_switches.is_on(OLD, {}) and tool_switches.is_on(LIVE, {})
    assert OLD not in _listed() and OLD in _listed(None)
    cfg.tool_overrides = {OLD: True}
    assert OLD in _listed() and tool_switches.hidden_reason(PANE, OLD) == ""
    cfg.tool_overrides = {}
    assert "is switched off" in tool_switches.hidden_reason(PANE, OLD)


def test_the_stored_choice_persists_like_any_tools_and_default_drops_it() -> None:
    names = frozenset(tools.tool_names())
    on = tool_switches.merged({OLD: True}, names, {})
    assert on == {OLD: True}
    assert tool_switches.merged({OLD: False}, names, on) == {}


def test_every_deprecated_tool_is_registered_off_and_none_is_a_live_tool_in_disguise() -> None:
    registered = set(tools.tool_names())
    dead, restored = deprecated_tools.DEPRECATED, restored_tools.RESTORED_OFF
    assert dead <= registered and restored <= registered and not dead & restored
    assert len(dead) == 5 and len(dead | restored) == 107
    assert tool_switches.DEFAULT_OFF == dead | restored | tool_switches.RARELY_USED
    assert "session_delete" not in dead | restored and tool_switches.is_on("session_delete", {})
    assert not any(tool_switches.is_on(n, {}) for n in dead | restored)


def test_a_dead_tool_stays_deprecated_and_a_restored_one_sits_in_its_real_section_still_default_off(cfg) -> None:
    doc = mcp_tool_routes.tools_answer()
    names = [g["group"] for g in doc["groups"]]
    assert names[-1] == deprecated_tools.GROUP and names.count(deprecated_tools.GROUP) == 1
    by_group = {g["group"]: {t["name"] for t in g["tools"]} for g in doc["groups"]}
    assert by_group[deprecated_tools.GROUP] == set(deprecated_tools.DEPRECATED)
    rows = {t["name"]: t for g in doc["groups"] for t in g["tools"]}
    assert rows[OLD]["enabled"] is False and rows[OLD]["default_enabled"] is False
    home = tool_groups.place_of(RESTORED).heading
    assert home != deprecated_tools.GROUP and RESTORED in by_group[home]
    assert rows[RESTORED]["enabled"] is False and rows[RESTORED]["default_enabled"] is False
    assert rows[LIVE]["enabled"] is True and LIVE not in by_group[deprecated_tools.GROUP]
    live = [n for n in tools.tool_names() if n not in deprecated_tools.DEPRECATED]
    assert tool_groups.group_map(live) == {n: g for n, g in tool_groups.group_map(tools.tool_names()).items() if n in live}


def test_a_stored_on_choice_survives_the_move_and_a_restored_tool_stays_off_for_everyone_else(cfg) -> None:
    cfg.tool_overrides = {name: True for name in OWNER_ON}
    stored = tool_switches.overrides()
    assert all(tool_switches.is_on(name, stored) and name in restored_tools.RESTORED_OFF for name in OWNER_ON)
    assert all(name in _listed() for name in OWNER_ON) and RESTORED not in _listed()
    names = frozenset(tools.tool_names())
    assert tool_switches.merged({"session_pin": True}, names, stored) == stored
    rows = {t["name"]: t for g in mcp_tool_routes.tools_answer()["groups"] for t in g["tools"]}
    assert all(rows[name]["enabled"] and not rows[name]["default_enabled"] for name in OWNER_ON)


def test_the_totals_and_every_sections_counts_add_up_and_follow_a_switch(cfg) -> None:
    doc = mcp_tool_routes.tools_answer()
    rows = [t for g in doc["groups"] for t in g["tools"]]
    for g in doc["groups"]:
        assert g["total"] == len(g["tools"]) and g["on"] == sum(1 for t in g["tools"] if t["enabled"])
    top = doc["totals"]
    assert top["registered"] == len(rows) == sum(g["total"] for g in doc["groups"])
    assert top["on"] == sum(g["on"] for g in doc["groups"]) and top["tokens_approximate"] is True
    assert top["tokens"] == sum(t["tokens"] for t in rows if t["enabled"] and not t["family_hidden"]) > 0
    cfg.tool_overrides = {RESTORED: True}
    more = mcp_tool_routes.tools_answer()["totals"]
    assert more["on"] == top["on"] + 1 and more["tokens"] > top["tokens"]


def test_the_token_estimate_is_characters_over_four_of_what_the_server_lists() -> None:
    one = {"name": "abcd", "description": "x" * 8, "inputSchema": {"type": "object"}}
    chars = 4 + 8 + len('{"type":"object"}')
    assert tool_counts.tool_tokens(one) == -(-chars // 4)
    assert tool_counts.tool_tokens({**one, "description": "x" * 48}) == tool_counts.tool_tokens(one) + 10
