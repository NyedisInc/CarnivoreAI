
from __future__ import annotations

import json
import os
import shlex
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_codex_parity_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_codex_parity_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.config import AgentsConfig, Settings, mcp_launch
from src.config.mcp import McpConfig
from src.config.provider_accounts import ProviderAccount
from src.config.session import SessionConfig
from src.core.account_switch import launch_env, shared_links
from src.core.mcp import agent_tool_switches, instructions
from src.core.skills.bundled_install import BUNDLED_ROOT
from src.core.skills.required import REQUIRED_SKILLS


def _supervisor_spec(command: str) -> dict:
    outer = shlex.split(command)
    inner = shlex.split(outer[2])
    assert any(word.endswith("codex_supervisor.py") for word in inner), inner
    return json.loads(next(word for word in inner if word.startswith('{"server":')))


def test_codex_developer_instructions_cover_local_server_switches_and_launch_line(monkeypatch) -> None:
    monkeypatch.setattr(agent_tool_switches, "current", lambda: agent_tool_switches.AgentToolSwitches(
        True, swarm=True, pack=True))
    text = instructions.codex_developer_instructions(launch_line="auto-delegate test line")
    assert "mcp__carnivore" in text
    assert "mcp__codex_apps__carnivore" in text
    assert "whoami" in text
    assert "agents_lookup" in text
    assert "task_manager_guide" in text
    assert "delegate" in text
    assert "auto-delegate test line" in text

    monkeypatch.setattr(agent_tool_switches, "current", lambda: agent_tool_switches.AgentToolSwitches(
        False, swarm=False, pack=False))
    minimal = instructions.codex_developer_instructions()
    assert "task_manager_guide" not in minimal
    assert "delegate" not in minimal
    assert "mcp__carnivore" in minimal


def test_codex_pane_launch_passes_developer_instructions_to_app_server_only(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("CLOUDE_STATE_DIR", str(tmp_path))
    s = Settings()
    monkeypatch.setattr(s, "port", 8123)
    monkeypatch.setattr(Settings, "load_auth_config", lambda self: SimpleNamespace(
        agents=AgentsConfig(), session=SessionConfig(), mcp=McpConfig(enabled=True),
        launch_profiles=None, byoai=None))

    cmd = s.get_agent_command(
        "codex", extra_args=["resume", "00000000-0000-4000-8000-000000000001"],
        pane_launch=True, launch_line="project auto-delegate line",
    )
    spec = _supervisor_spec(cmd)
    dev_entries = [w for w in spec["server"] if w.startswith("developer_instructions=")]
    assert len(dev_entries) == 1
    decoded = json.loads(dev_entries[0].split("=", 1)[1])
    assert "mcp__carnivore" in decoded
    assert "mcp__codex_apps__carnivore" in decoded
    assert "project auto-delegate line" in decoded
    assert spec["tui"][:2] == ["resume", "00000000-0000-4000-8000-000000000001"]
    assert not any(w.startswith("developer_instructions=") for w in spec["tui"])

    non_pane = s.get_agent_command("codex", extra_args=["--x"], pane_launch=False)
    assert "developer_instructions" not in non_pane
    assert mcp_launch.codex_instruction_args("") == []


def test_ensure_codex_shared_links_links_agents_md_safely(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    default_codex = tmp_path / ".codex"
    default_codex.mkdir()
    agents_md = default_codex / "AGENTS.md"
    agents_md.write_text("# Global Codex Rules\n", encoding="utf-8")

    managed_home = tmp_path / ".carnivore" / "accounts" / "nyedis"
    managed_home.mkdir(parents=True)

    first = shared_links.ensure_codex_shared_links(str(managed_home), managed=True)
    assert first["AGENTS.md"] == shared_links.LINKED
    assert first["AGENTS.override.md"] == shared_links.SOURCE_MISSING
    link_path = managed_home / "AGENTS.md"
    assert link_path.is_symlink() and Path(os.path.realpath(link_path)) == Path(os.path.realpath(agents_md))

    second = shared_links.ensure_codex_shared_links(str(managed_home), managed=True)
    assert second["AGENTS.md"] == shared_links.ALREADY_LINKED

    unmanaged = tmp_path / "custom-codex"
    unmanaged.mkdir()
    assert shared_links.ensure_codex_shared_links(str(unmanaged), managed=False) == {}
    assert not (unmanaged / "AGENTS.md").exists()

    with_own = tmp_path / ".carnivore" / "accounts" / "own"
    with_own.mkdir(parents=True)
    (with_own / "AGENTS.md").write_text("# Own\n", encoding="utf-8")
    res_own = shared_links.ensure_codex_shared_links(str(with_own), managed=True)
    assert res_own["AGENTS.md"] == shared_links.PRESENT
    assert (with_own / "AGENTS.md").read_text(encoding="utf-8") == "# Own\n"

    other = tmp_path / "other.md"
    other.write_text("# Other\n", encoding="utf-8")
    with_foreign = tmp_path / ".carnivore" / "accounts" / "foreign"
    with_foreign.mkdir(parents=True)
    os.symlink(str(other), with_foreign / "AGENTS.md")
    res_foreign = shared_links.ensure_codex_shared_links(str(with_foreign), managed=True)
    assert res_foreign["AGENTS.md"] == shared_links.FOREIGN_LINK

    assert shared_links.ensure_codex_shared_links(str(default_codex), managed=True) == {}


def test_codex_launch_env_links_agents_md_for_managed_account(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    default_codex = tmp_path / ".codex"
    default_codex.mkdir()
    (default_codex / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")

    managed_home = tmp_path / ".carnivore" / "accounts" / "work-codex"
    managed_home.mkdir(parents=True)
    account = ProviderAccount(id="work-codex", name="Work Codex", provider="codex", managed=True)

    env = launch_env.profile_env_for(account)
    assert env == {"CODEX_HOME": str(managed_home)}
    assert (managed_home / "AGENTS.md").is_symlink()


def test_bundled_carnivore_skill_is_required_and_valid() -> None:
    entry = next(s for s in REQUIRED_SKILLS if s.item_id == "carnivore/carnivore")
    assert entry.required is True and entry.folder == "carnivore" and entry.switch == ""
    text = (BUNDLED_ROOT / "carnivore" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\nname: carnivore\n")
    assert "mcp__carnivore" in text
    assert "mcp__codex_apps__carnivore" in text
