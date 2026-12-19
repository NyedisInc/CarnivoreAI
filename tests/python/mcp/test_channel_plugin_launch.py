
from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from src.config import agent_command, claude_settings_arg, mcp_launch
from src.core.beast_prompts import launch_hooks
from src.core.channel_plugin import approval, launch_choice, provision
from src.core.mcp import channel as channel_events
from src.core.mcp import instructions
from src.core.session_delivery import delivery_confirm

PLUGIN_FLAG = "--channels=plugin:carnivore@carnivore"
DEV_FLAG = "--dangerously-load-development-channels=server:carnivore"
APPROVED: Dict[str, Any] = {"channelsEnabled": True, "allowedChannelPlugins": [
    {"marketplace": "claude-plugins-official", "plugin": "telegram"}, {"marketplace": "carnivore", "plugin": "carnivore"}]}


def write_managed(tmp_path: Path, doc: Any) -> Path:
    path = tmp_path / "managed-settings.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    return path


@pytest.fixture
def bridge(tmp_path: Path) -> Path:
    script = tmp_path / "stdio_bridge.py"
    script.write_text("# bridge stand-in\n")
    return script


def settings_docs(args: List[str]) -> List[dict]:
    return [json.loads(args[i + 1]) for i, a in enumerate(args) if a == "--settings"]



@pytest.mark.parametrize("doc,expected", [
    (APPROVED, True),
    ({**APPROVED, "channelsEnabled": False}, False),
    ({**APPROVED, "channelsEnabled": "true"}, False),
    ({"allowedChannelPlugins": APPROVED["allowedChannelPlugins"]}, False),
    ({"channelsEnabled": True, "allowedChannelPlugins": [{"marketplace": "carnivore", "plugin": "other"}]}, False),
    ({"channelsEnabled": True, "allowedChannelPlugins": [{"marketplace": "other", "plugin": "carnivore"}]}, False),
    ({"channelsEnabled": True, "allowedChannelPlugins": "carnivore@carnivore"}, False),
    ({"channelsEnabled": True}, False),
    ([APPROVED], False),
])
def test_only_a_positive_entry_approves(tmp_path: Path, doc: Any, expected: bool) -> None:
    assert approval.plugin_approved(write_managed(tmp_path, doc)) is expected


def test_absent_unreadable_and_malformed_files_are_not_approval(tmp_path: Path) -> None:
    assert approval.plugin_approved(tmp_path / "missing.json") is False
    assert approval.plugin_approved(write_managed(tmp_path, "{not json")) is False
    assert approval.plugin_approved(tmp_path) is False


def test_the_default_path_is_read_at_call_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(approval, "MANAGED_SETTINGS_PATH", write_managed(tmp_path, APPROVED))
    assert approval.plugin_approved() is True



def test_the_patch_keeps_every_caller_key_and_a_permission_deny_list(tmp_path: Path) -> None:
    theirs = tmp_path / "agent.json"
    theirs.write_text(json.dumps({"permissions": {"deny": ["Bash(rm:*)"]}, "env": {"A": "1"}}))
    merged = claude_settings_arg.merge(["--resume", "u", "--settings", str(theirs)], {"enabledPlugins": {"p@m": True}})
    assert merged is not None and merged.count("--settings") == 1
    assert settings_docs(merged)[0] == {"permissions": {"deny": ["Bash(rm:*)"]}, "env": {"A": "1"}, "enabledPlugins": {"p@m": True}}


def test_an_unreadable_or_conflicting_caller_document_merges_to_none(tmp_path: Path) -> None:
    assert claude_settings_arg.merge(["--settings", str(tmp_path / "gone.json")], {"a": 1}) is None
    assert claude_settings_arg.merge(["--settings", "[1]"], {"a": 1}) is None
    assert claude_settings_arg.merge(["--settings", '{"a":2}'], {"a": 1}) is None
    assert claude_settings_arg.merge(["--settings=" + '{"a":{"b":1}}'], {"a": {"c": 2}}) == ['--settings={"a":{"b":1,"c":2}}']


def test_hooks_and_the_plugin_land_in_one_document_with_a_swarm_agents_rules(tmp_path: Path, bridge: Path) -> None:
    swarm = tmp_path / "swarm-agent.json"
    swarm.write_text(json.dumps({"permissions": {"deny": ["Task"]}, "hooks": {"PreToolUse": [{"matcher": "X", "hooks": []}]}}))
    hooked = launch_hooks.add_hooks(["--settings", str(swarm)], delegate=True, permission=False)
    out = launch_choice.plugin_args(hooked, tmp_path / "state", managed_path=write_managed(tmp_path, APPROVED), bridge_script=bridge)
    assert out is not None and out.count("--settings") == 1
    doc = settings_docs(out)[0]
    assert doc["permissions"] == {"deny": ["Task"]}
    assert len(doc["hooks"]["PreToolUse"]) == 3
    assert doc["enabledPlugins"] == {"carnivore@carnivore": True}
    assert doc["extraKnownMarketplaces"]["carnivore"]["source"] == {"source": "directory", "path": str(tmp_path / "state" / "channel-plugin")}



def test_approved_with_the_folder_writable_chooses_the_plugin(tmp_path: Path, bridge: Path) -> None:
    out = launch_choice.plugin_args(["--model", "m"], tmp_path / "state", managed_path=write_managed(tmp_path, APPROVED), bridge_script=bridge)
    assert out is not None and out[:2] == ["--model", "m"]
    root = tmp_path / "state" / "channel-plugin"
    assert (root / ".claude-plugin" / "marketplace.json").is_file()
    assert json.loads((root / "plugins/carnivore/.claude-plugin/plugin.json").read_text())["channels"] == [{"server": "carnivore"}]


@pytest.mark.parametrize("managed", ["absent", "malformed", "disabled", "unlisted"])
def test_anything_short_of_a_positive_approval_keeps_the_dev_flag(tmp_path: Path, bridge: Path, managed: str) -> None:
    path = {"absent": tmp_path / "nope.json", "malformed": write_managed(tmp_path, "{"),
            "disabled": write_managed(tmp_path, {**APPROVED, "channelsEnabled": False}),
            "unlisted": write_managed(tmp_path, {"channelsEnabled": True, "allowedChannelPlugins": []})}[managed]
    assert launch_choice.plugin_args([], tmp_path / "state", managed_path=path, bridge_script=bridge) is None
    assert not (tmp_path / "state").exists(), "nothing is written for a launch that will not use the plugin"


def test_a_missing_bridge_script_or_an_unwritable_folder_keeps_the_dev_flag(tmp_path: Path, bridge: Path) -> None:
    managed = write_managed(tmp_path, APPROVED)
    assert launch_choice.plugin_args([], tmp_path / "state", managed_path=managed, bridge_script=tmp_path / "missing.py") is None
    assert launch_choice.plugin_args([], tmp_path / "state", managed_path=managed, bridge_script=None) is None
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the state directory should be")
    assert launch_choice.plugin_args([], blocker / "state", managed_path=managed, bridge_script=bridge) is None


def test_the_generated_folder_is_idempotent_and_holds_no_secret(tmp_path: Path, bridge: Path) -> None:
    root = provision.ensure_marketplace(tmp_path, bridge)
    first = {p: p.stat().st_mtime_ns for p in root.rglob("*.json")}
    assert provision.ensure_marketplace(tmp_path, bridge) == root
    assert {p: p.stat().st_mtime_ns for p in root.rglob("*.json")} == first, "an unchanged file is not rewritten"
    server = json.loads((root / "plugins/carnivore/.mcp.json").read_text())["mcpServers"]["carnivore"]
    assert server["args"] == [str(bridge), "--channel-only"]
    assert server["env"]["CLOUDECODE_HOOK_TOKEN"] == "${CLOUDECODE_HOOK_TOKEN}"



def registration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, managed: Optional[Any], args: List[str], bridge: Path) -> List[str]:
    monkeypatch.setattr(approval, "MANAGED_SETTINGS_PATH", write_managed(tmp_path, managed) if managed is not None else tmp_path / "none.json")
    monkeypatch.setattr(launch_choice, "BRIDGE_SCRIPT", bridge)
    monkeypatch.setattr(mcp_launch.claude_args, "__defaults__", (False, bridge, False))
    return agent_command._with_claude_registration(args, True, lambda: str(tmp_path / "state"))


def test_an_approved_launch_uses_the_plugin_flag_and_never_the_dev_flag(tmp_path, monkeypatch, bridge) -> None:
    args = registration(tmp_path, monkeypatch, APPROVED, ["--resume", "u"], bridge)
    assert PLUGIN_FLAG in args and not any(a.startswith(mcp_launch.CLAUDE_DEV_CHANNELS_FLAG) for a in args)
    assert args.count("--settings") == 1 and args[args.index("--resume") + 1] == "u"
    main = json.loads(next(a for a in args if a.startswith("--mcp-config={")).split("=", 1)[1])["mcpServers"]["carnivore"]
    assert main["env"]["CARNIVORE_MCP_CHANNEL"] == "header", "the main server marks the launch but holds no stream"


def test_an_unapproved_launch_is_exactly_todays_dev_flag(tmp_path, monkeypatch, bridge) -> None:
    args = registration(tmp_path, monkeypatch, None, ["--resume", "u"], bridge)
    assert DEV_FLAG in args and not any(a.startswith("--channels") for a in args) and "--settings" not in args
    main = json.loads(next(a for a in args if a.startswith("--mcp-config={")).split("=", 1)[1])["mcpServers"]["carnivore"]
    assert main["env"]["CARNIVORE_MCP_CHANNEL"] == "1"


def test_channels_off_adds_neither_flag(tmp_path, monkeypatch, bridge) -> None:
    monkeypatch.setattr(approval, "MANAGED_SETTINGS_PATH", write_managed(tmp_path, APPROVED))
    args = agent_command._with_claude_registration(["--resume", "u"], False, lambda: str(tmp_path / "state"))
    assert not any(a.startswith(("--channels", mcp_launch.CLAUDE_DEV_CHANNELS_FLAG)) for a in args)


def test_no_token_or_credential_value_is_on_argv(tmp_path, monkeypatch, bridge) -> None:
    args = registration(tmp_path, monkeypatch, APPROVED, [], bridge)
    line = shlex.join(args)
    assert "${CLOUDECODE_HOOK_TOKEN}" in line
    assert "Bearer" not in line and "tok-" not in line
    plugin = (tmp_path / "state/channel-plugin/plugins/carnivore/.mcp.json").read_text()
    assert "Bearer" not in plugin and "${CLOUDECODE_HOOK_TOKEN}" in plugin


def test_the_app_injected_flag_list_names_the_plugin_flag() -> None:
    from src.core.session_agent_infer import PER_RUN_FLAGS

    assert "--channels" in mcp_launch.APP_INJECTED_CLAUDE_FLAGS and "--channels" in PER_RUN_FLAGS



def record(source: str, body: str = "do the thing") -> str:
    return json.dumps({"type": "user", "message": {"role": "user", "content": f'<channel source="{source}" source_kind="huddle">\n{body}\n</channel>'}})


@pytest.mark.parametrize("source,seen", [
    ("carnivore", True), ("plugin:carnivore:carnivore", True),
    ("plugin:carnivore:carnivore2", False), ("xcarnivore", False), ("plugin:other:carnivore", False), ("", False),
])
def test_delivery_is_confirmed_for_exactly_our_two_labels(tmp_path: Path, source: str, seen: bool) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text("{}\n" + record(source) + "\n")
    assert delivery_confirm.body_seen_after(path, 3, "do the thing") is seen


def test_the_body_with_no_channel_tag_is_not_a_delivery(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "do the thing"}}) + "\n")
    assert delivery_confirm.body_seen_after(path, 0, "do the thing") is False


def test_the_channel_rule_names_both_labels_and_still_fits_the_guide() -> None:
    text = instructions.guide(None, channel=True)
    assert '<channel source="carnivore"' in text and '<channel source="plugin:carnivore:carnivore"' in text
    assert len(text) <= instructions.MAX_CHARS
    assert channel_events.CHANNEL_SOURCES == ("carnivore", "plugin:carnivore:carnivore")
