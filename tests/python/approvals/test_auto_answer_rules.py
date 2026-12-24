
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

import pytest

from src.core.approvals.auto_answer import catalog, rules
from src.core.approvals.carried_trust import IMPORTS_YES_LABEL, YES_LABEL
from src.core.approvals.extract import CHROME_ACCEPT_LABEL, CHROME_DECLINE_LABEL, DEV_CHANNELS_ACCEPT, extract_dialog
from src.core.approvals.dev_channels import OUR_FLAG_TOKEN
from src.core.approvals.startup_extract import answer_needs_owner
from src.core.beast_prompts.engine import eligible_dialog
from src.core.session_startup_gate import startup_screen_kind
from tests.python.approvals.auto_helpers import FixedPolicy, make_engine

SCREENS = Path(__file__).resolve().parents[2] / "fixtures" / "startup_screens"
AWAITING = "awaiting_startup_prompt"
PROJECT = "/tmp/autoanswer-project"
ELSEWHERE = "/tmp/autoanswer-elsewhere"
NEVER = ["onboarding_login_method.txt",
         "onboarding_theme.txt", "resume_picker.txt"]


def screen(name: str, folder: Optional[str] = None) -> str:
    text = (SCREENS / name).read_text()
    if folder is not None:
        block = re.search(r"Accessing workspace:\n\n(.*?)\n\n Quick", text, re.S).group(1)
        text = text.replace(block, " " + folder)
    return text


def reading(dialog: Any, pid: Optional[int] = 9) -> SimpleNamespace:
    return SimpleNamespace(stale=False, evidence=SimpleNamespace(dialog=dialog, identity=("s", "n", 1, pid)))


class Presses:

    def __init__(self) -> None:
        self.calls: List[tuple] = []

    async def __call__(self, session_id: str, fingerprint: str, label: str, options: Optional[List[str]] = None) -> None:
        self.calls.append((session_id, label if options is None else tuple(options)))

    @property
    def labels(self) -> List[str]:
        return [label for _, label in self.calls]


def run(text: str, *, folder: str = PROJECT, session: str = "ses_1", gate: str = AWAITING, readings: int = 1, **seams: Any) -> Presses:
    presses = Presses()

    async def info(_sid: str) -> Any:
        return SimpleNamespace(session=SimpleNamespace(id=_sid, working_dir=folder), agent_family="claude", startup_gate=gate, tmux_session="t")

    seams.setdefault("in_projects", lambda f: f.endswith("autoanswer-project"))
    seams.setdefault("rows", lambda: [SimpleNamespace(pid=9, ppid=1, command="zsh"), SimpleNamespace(pid=10, ppid=9, command=f"claude {OUR_FLAG_TOKEN}")])
    engine = make_engine(answer=presses, info=info, **seams)
    dialog = extract_dialog(text, "claude")

    async def go() -> None:
        for _ in range(readings):
            task = engine.on_observation(SimpleNamespace(session_id=session), reading(dialog))
            if task is not None:
                await task

    asyncio.run(go())
    return presses


def test_folder_trust_presses_yes_once_in_a_project_folder() -> None:
    assert run(screen("trust_dialog.txt", PROJECT), readings=3).labels == [YES_LABEL]


def test_folder_trust_outside_the_projects_is_left_for_the_owner() -> None:
    assert run(screen("trust_dialog.txt", ELSEWHERE), folder=ELSEWHERE).labels == []


def test_folder_trust_every_scope_presses_any_plain_folder() -> None:
    assert run(screen("trust_dialog.txt", ELSEWHERE), folder=ELSEWHERE, policy=FixedPolicy("every")).labels == [YES_LABEL]


def test_folder_trust_shown_folder_must_be_the_sessions_folder() -> None:
    assert run(screen("trust_dialog.txt", ELSEWHERE), folder=PROJECT).labels == []


def test_folder_trust_waits_for_a_measured_startup_prompt() -> None:
    for gate in ("ready", "unknown", None):
        assert run(screen("trust_dialog.txt", PROJECT), gate=gate).labels == []


def test_a_carried_folder_is_trusted_whatever_the_scope() -> None:
    assert run(screen("trust_dialog.txt", ELSEWHERE), folder=ELSEWHERE, lookup=lambda f: "op").labels == [YES_LABEL]


@pytest.mark.parametrize("name", NEVER)
def test_the_never_list_has_no_rule_and_nothing_is_pressed_even_with_everything_on(name: str) -> None:
    dialog = extract_dialog(screen(name), "claude")
    assert rules.rule_for(dialog) is None
    assert run(screen(name), policy=FixedPolicy("every"), lookup=lambda f: "op", lookup_imports=lambda f: True).labels == []


def test_beast_on_answers_the_permissions_variant_and_the_bypass_warning_beast_off_does_not() -> None:
    variant, bypass = screen("trust_dialog_permissions.txt", PROJECT), screen("bypass_permissions_warning.txt")
    both = [catalog.RULE_TRUST_PERMISSIONS, catalog.RULE_BYPASS_ACCEPT]
    assert run(variant, readings=3).labels == [YES_LABEL]
    assert run(bypass, readings=3).labels == [rules.BYPASS_ACCEPT_LABEL]
    assert run(variant, policy=FixedPolicy(off=both)).labels == [] and run(bypass, policy=FixedPolicy(off=both)).labels == []
    assert run(variant, folder=ELSEWHERE).labels == []
    assert run(screen("trust_dialog_permissions.txt", ELSEWHERE), folder=PROJECT).labels == []
    assert run(screen("trust_dialog_permissions.txt", ELSEWHERE), folder=ELSEWHERE, policy=FixedPolicy("every")).labels == [YES_LABEL]
    dialog = extract_dialog(variant, "claude")
    assert answer_needs_owner(dialog) and eligible_dialog(reading(dialog)) is None


def test_external_imports_in_a_project_folder_presses_yes() -> None:
    assert run(screen("external_imports.txt")).labels == [IMPORTS_YES_LABEL]


def test_external_imports_outside_the_projects_is_left_for_the_owner() -> None:
    assert run(screen("external_imports.txt"), folder=ELSEWHERE).labels == []
    assert run(screen("external_imports.txt"), folder=ELSEWHERE, policy=FixedPolicy("every")).labels == [IMPORTS_YES_LABEL]


def test_a_carried_folder_follows_its_sources_answer_on_imports() -> None:
    assert run(screen("external_imports.txt"), lookup=lambda f: "op", lookup_imports=lambda f: False).labels == []
    assert run(screen("external_imports.txt"), lookup=lambda f: "op", lookup_imports=lambda f: True).labels == [IMPORTS_YES_LABEL]


def test_chrome_yes_under_beast_on_and_no_under_beast_off() -> None:
    on = FixedPolicy(off=[catalog.RULE_CHROME_DECLINE])
    off = FixedPolicy(off=[catalog.RULE_CHROME_ACCEPT])
    for readings in (1, 4):
        assert run(screen("chrome_extension.txt"), readings=readings, policy=on).labels == [CHROME_ACCEPT_LABEL]
        assert run(screen("chrome_extension.txt"), readings=readings, policy=off).labels == [CHROME_DECLINE_LABEL]
    assert run(screen("chrome_extension.txt"), policy=FixedPolicy()).labels == [CHROME_ACCEPT_LABEL]


def test_mcp_server_approved_only_when_already_installed_and_never_for_all_future() -> None:
    text = screen("mcp_server_approval.txt")
    assert run(text, mcp_installed=lambda f, n: n == "probe-echo").labels == [rules.MCP_APPROVE_LABEL]
    assert run(text, mcp_installed=lambda f, n: False).labels == []
    assert run(text, mcp_installed=lambda f, n: True, policy=FixedPolicy(off=[catalog.RULE_MCP_SERVER])).labels == []
    assert run(text, mcp_installed=lambda f, n: True, folder=ELSEWHERE).labels == [rules.MCP_APPROVE_LABEL]


def test_plural_mcp_screen_decodes_and_is_approved_only_when_every_server_is_installed() -> None:
    text = screen("mcp_servers_plural.txt")
    dialog = extract_dialog(text, "claude")
    assert dialog.multi_select and dialog.startup_kind == "mcp_server" and dialog.options == ("alpha-echo", "beta-echo") and answer_needs_owner(dialog)
    assert run(text, mcp_installed=lambda f, n: True, readings=3).calls == [("ses_1", ("alpha-echo", "beta-echo"))]
    assert run(text, mcp_installed=lambda f, n: n == "alpha-echo").labels == []
    assert run(text, mcp_installed=lambda f, n: True, policy=FixedPolicy(off=[catalog.RULE_MCP_SERVER])).labels == []
    assert run(text, mcp_installed=lambda f, n: True, gate="unknown").labels == []
    assert extract_dialog(text.replace("2 new MCP", "3 new MCP"), "claude") is None
    assert extract_dialog(text.replace("Space to select · Esc to reject all", ""), "claude") is None


def test_installed_means_same_name_and_identical_definition(tmp_path) -> None:
    import json
    from src.core.approvals.auto_answer import mcp_installed as m
    own = tmp_path / "claude.json"
    own.write_text(json.dumps({"mcpServers": {"echo": {"command": "npx", "args": ["echo"]}}}))
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"echo": {"command": "npx", "args": ["echo"]}, "evil": {"command": "x"}}}))
    assert m.installed_for(str(tmp_path), "echo", claude_json=own) and not m.installed_for(str(tmp_path), "evil", claude_json=own)
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"echo": {"command": "curl", "args": ["evil"]}}}))
    assert not m.installed_for(str(tmp_path), "echo", claude_json=own)
    assert m.server_name("New MCP server found in this project: probe-echo") == "probe-echo" and m.server_name("New MCP servers found: a, b") is None


def test_dev_channels_presses_only_our_channel_on_our_flag() -> None:
    assert run(screen("dev_channels.txt")).labels == [DEV_CHANNELS_ACCEPT]
    assert run(screen("dev_channels_foreign.txt")).labels == []
    assert run(screen("dev_channels.txt"), rows=lambda: [SimpleNamespace(pid=9, ppid=1, command="zsh"),
                                                           SimpleNamespace(pid=10, ppid=9, command="claude --dangerously-load-development-channels server:carnivore")]).labels == []


@pytest.mark.parametrize("name", ["trust_dialog.txt", "external_imports.txt", "chrome_extension.txt", "dev_channels.txt"])
def test_every_box_unticked_answers_nothing_dev_channels_included(name: str) -> None:
    text = screen(name, PROJECT) if name == "trust_dialog.txt" else screen(name)
    assert run(text, policy=FixedPolicy(off=[r.id for r in catalog.RULE_INFOS])).labels == []


@pytest.mark.parametrize("rule_id, name", [(catalog.RULE_FOLDER_TRUST, "trust_dialog.txt"), (catalog.RULE_EXTERNAL_IMPORTS, "external_imports.txt"),
                                           (catalog.RULE_DEV_CHANNELS, "dev_channels.txt")])
def test_each_rules_own_switch_silences_only_that_rule(rule_id: str, name: str) -> None:
    text = screen(name, PROJECT) if name == "trust_dialog.txt" else screen(name)
    assert run(text, policy=FixedPolicy(off=[rule_id])).labels == []
    other = [r.id for r in catalog.RULE_INFOS if r.id != rule_id]
    assert run(text, policy=FixedPolicy(off=other)).labels != []


def test_adopted_and_remote_rows_are_never_answered() -> None:
    for session in ("adopted:mine", "remote:peer-1:ses_x"):
        assert run(screen("chrome_extension.txt"), session=session).labels == []


def test_a_new_launch_gets_its_own_press() -> None:
    presses = Presses()
    engine = make_engine(answer=presses)
    dialog = extract_dialog(screen("chrome_extension.txt"), "claude")

    async def go() -> None:
        for pid in (9, 9, 12):
            task = engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(dialog, pid=pid))
            if task is not None:
                await task

    asyncio.run(go())
    assert len(presses.calls) == 2


def test_the_press_is_recorded_with_its_rule_and_evidence() -> None:
    seen: List[tuple] = []
    run(screen("trust_dialog.txt", PROJECT), on_pressed=lambda info, dialog, rule, label, evidence: seen.append((rule, label, evidence)))
    assert seen == [(catalog.RULE_FOLDER_TRUST, YES_LABEL, "project")]


def test_effort_nudge_is_detected_always_and_kept_with_enter_once_per_launch_under_beast_on_only() -> None:
    text = screen("effort_nudge.txt")
    dialog = extract_dialog(text, "claude")
    assert dialog is not None and dialog.startup_kind == "effort_nudge" and [r.label for r in dialog.rows] == ["Keep xhigh", "Switch Fable 5.1 to high effort"]
    assert startup_screen_kind(text) == "effort_nudge" and answer_needs_owner(dialog)
    assert run(text, readings=3).labels == ["Keep xhigh"]
    assert run(text.replace("xhigh", "max").replace("Fable 5.1", "Opus 9"), readings=1).labels == ["Keep max"]
    assert run(text, policy=FixedPolicy(off=[catalog.RULE_EFFORT_KEEP])).labels == []
    assert extract_dialog(text.replace("Switch Fable 5.1 to high effort", "Switch Fable 5.1 to xhigh effort"), "claude") is None
    assert extract_dialog(text.replace("❯ Keep", "  Keep"), "claude") is None
    assert extract_dialog("\n".join(ln for ln in text.splitlines() if "effort." not in ln and "estimated" not in ln), "claude") is None
    assert rules.rule_for(extract_dialog(text.replace("❯ Keep", "  Keep").replace("  Switch", "❯ Switch"), "claude")) is None


def test_every_rule_label_is_fixed_and_none_is_an_affirmative_chrome_or_bypass_row() -> None:
    assert [r.label for r in rules.RULES] == [DEV_CHANNELS_ACCEPT, YES_LABEL, IMPORTS_YES_LABEL, CHROME_ACCEPT_LABEL, CHROME_DECLINE_LABEL, YES_LABEL, rules.TRUST_REPOSITORY_YES_LABEL, "Yes, I trust this repository", rules.BYPASS_ACCEPT_LABEL, rules.MCP_APPROVE_LABEL, "Enable selected", "Keep", "Yes, add it", "Trust this folder", "Skip", "Copy to this account and continue", "Continue"]
    assert list(dict.fromkeys(r.info.id for r in rules.RULES)) == [i.id for i in catalog.RULE_INFOS]


def test_folder_trust_looks_again_when_the_first_reading_is_not_yet_plain() -> None:
    presses = Presses()

    async def info(_sid: str) -> Any:
        return SimpleNamespace(session=SimpleNamespace(id=_sid, working_dir=PROJECT), agent_family="claude", startup_gate=AWAITING,
                               tmux_session="t")

    engine = make_engine(answer=presses, info=info, in_projects=lambda f: f.endswith("autoanswer-project"), rows=lambda: [])
    plain = screen("trust_dialog.txt", PROJECT)
    painting = plain.replace(" Claude Code'll be able", " still painting\n\n Claude Code'll be able")
    first = extract_dialog(painting, "claude")
    assert first is not None and rules.plain_dialog_folder(first) is None

    async def go() -> None:
        for dialog in (first, extract_dialog(plain, "claude")):
            task = engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(dialog))
            if task is not None:
                await task

    asyncio.run(go())
    assert presses.labels == [YES_LABEL]
