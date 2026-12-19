
from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Optional

import pytest

from src.config.agent_command import agent_command
from src.config.agents import AgentsConfig
from src.core.session_titles import remote_control_launch as rc

NAME = "Spike"
FLAG = f"--remote-control={NAME}"


def _write(directory: Path, document: dict, filename: str = "settings.json") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.fixture()
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work = tmp_path / "acct-work"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(rc, "MANAGED_SETTINGS_PATH", str(tmp_path / "no-managed.json"))
    monkeypatch.setattr(rc, "_probed_version", lambda: (2, 1, 341))
    dirs = {None: None, "work": str(work)}
    monkeypatch.setattr(rc, "_config_dir_of_pane_env", lambda account: dirs[account])
    return type("World", (), {"home": home, "default": home / ".claude", "work": work, "root": tmp_path,
                              "dirs": dirs, "mp": monkeypatch})


def _launch(world, args, *, account: Optional[str] = None, project: Optional[str] = None, remote_control=True,
            agent_type: str = "claude") -> str:
    with rc.launching_on(account):
        return agent_command(
            agent_type, agents=AgentsConfig(), resolve_state_dir=lambda: str(world.root / "state"),
            disable_alternate_screen=lambda: False, extra_args=list(args), remote_control=remote_control,
            working_dir=project)


def _words(command: str) -> list:
    out = []
    for word in shlex.split(command):
        out.append(word)
        if " " in word:
            try:
                out.extend(shlex.split(word))
            except ValueError:
                pass
    return out


def test_flag_present_when_the_setting_is_true(world):
    _write(world.default, {rc.SETTING_KEY: True})
    assert FLAG in _words(_launch(world, ["--name", NAME]))


def test_flag_absent_when_false_absent_or_unreadable(world):
    for document in ({rc.SETTING_KEY: False}, {}, {rc.SETTING_KEY: "yes"}):
        _write(world.default, document)
        assert FLAG not in _words(_launch(world, ["--name", NAME]))
    (world.default / "settings.json").write_text("{not json", encoding="utf-8")
    assert FLAG not in _words(_launch(world, ["--name", NAME]))
    (world.default / "settings.json").unlink()
    assert FLAG not in _words(_launch(world, ["--name", NAME]))


def test_resume_launch_carries_it_and_a_create_launch_too(world):
    _write(world.default, {rc.SETTING_KEY: True})
    resumed = _words(_launch(world, ["--resume", "abc", "--name", NAME]))
    assert FLAG in resumed and "--resume" in resumed
    created = _words(_launch(world, ["--name", NAME]))
    assert FLAG in created


def test_the_target_accounts_setting_decides_on_a_switch(world):
    _write(world.default, {rc.SETTING_KEY: False})
    _write(world.work, {rc.SETTING_KEY: True})
    assert FLAG in _words(_launch(world, ["--resume", "abc", "--name", NAME], account="work"))
    assert FLAG not in _words(_launch(world, ["--resume", "abc", "--name", NAME], account=None))
    _write(world.default, {rc.SETTING_KEY: True})
    _write(world.work, {rc.SETTING_KEY: False})
    assert FLAG not in _words(_launch(world, ["--resume", "abc", "--name", NAME], account="work"))
    assert FLAG in _words(_launch(world, ["--resume", "abc", "--name", NAME], account=None))


def test_the_final_pane_env_decides_over_what_the_account_alone_would_give(world):
    _write(world.default, {rc.SETTING_KEY: False})
    _write(world.work, {rc.SETTING_KEY: True})
    args = ["--name", NAME]
    with rc.launching_in(str(world.work)):
        assert FLAG in _words(_launch(world, args, account=None))
    _write(world.default, {rc.SETTING_KEY: True})
    _write(world.work, {rc.SETTING_KEY: False})
    with rc.launching_in(str(world.work)):
        assert FLAG not in _words(_launch(world, args, account=None))
    with rc.launching_in(None):
        assert FLAG in _words(_launch(world, args, account="work"))
    assert FLAG not in _words(_launch(world, args, account="work")), "the declaration must end with its block"


def test_not_duplicated_when_args_or_profile_carry_it(world):
    _write(world.default, {rc.SETTING_KEY: True})
    for carried in (["--remote-control"], ["--rc=Other"], ["--remote-control=Other"], ["--no-remote-control"]):
        words = _words(_launch(world, [*carried, "--name", NAME]))
        assert FLAG not in words
    assert rc.add_to_args(["--name", NAME], profile_flags=["--rc"]) == ["--name", NAME]


def test_never_on_a_one_shot_or_without_a_name_or_off_the_pane_path(world):
    _write(world.default, {rc.SETTING_KEY: True})
    assert FLAG not in _words(_launch(world, ["--name", NAME, "-p"]))
    assert not any(w.startswith("--remote-control") for w in _words(_launch(world, ["--resume", "abc"])))
    assert FLAG not in _words(_launch(world, ["--name", NAME], remote_control=False))


def test_awkward_names_are_one_glued_token_each(world):
    _write(world.default, {rc.SETTING_KEY: True})
    for name in ("two words", "-leading dash", 'say "hi" and \'bye\'', "naïve 日本語", "a=b", "$(touch x) `y`"):
        command = _launch(world, ["--name", name, "do the thing"])
        assert f"--remote-control={name}" in _words(command), name


def test_glued_flag_never_swallows_a_following_prompt(world):
    _write(world.default, {rc.SETTING_KEY: True})
    out = rc.add_to_args(["--name", "x", "the prompt"], account_dir=lambda a: None)
    assert out.index("--remote-control=x") == len(out) - 1 and "the prompt" in out


def test_non_claude_families_are_untouched(world):
    _write(world.default, {rc.SETTING_KEY: True})
    for family in ("codex", "shell"):
        words = _words(_launch(world, ["--name", NAME], agent_type=family))
        assert not any(w.startswith("--remote-control") for w in words), family


def test_project_settings_can_only_turn_it_off(world):
    _write(world.default, {rc.SETTING_KEY: True})
    project = world.root / "proj"
    assert FLAG in _words(_launch(world, ["--name", NAME], project=str(project)))
    _write(project / ".claude", {rc.SETTING_KEY: False}, "settings.local.json")
    assert FLAG not in _words(_launch(world, ["--name", NAME], project=str(project)))
    _write(world.default, {rc.SETTING_KEY: False})
    other = world.root / "proj2"
    _write(other / ".claude", {rc.SETTING_KEY: True})
    assert FLAG not in _words(_launch(world, ["--name", NAME], project=str(other)))


def test_managed_settings_win_both_ways(world):
    managed = world.root / "managed.json"
    world.mp.setattr(rc, "MANAGED_SETTINGS_PATH", str(managed))
    _write(world.default, {rc.SETTING_KEY: True})
    managed.write_text(json.dumps({rc.SETTING_KEY: False}))
    assert FLAG not in _words(_launch(world, ["--name", NAME]))
    managed.write_text(json.dumps({rc.SETTING_KEY: True}))
    _write(world.default, {rc.SETTING_KEY: False})
    assert FLAG in _words(_launch(world, ["--name", NAME]))


def test_legacy_global_config_counts_only_without_the_user_key(world):
    (world.home / ".claude.json").write_text(json.dumps({rc.SETTING_KEY: True}))
    assert FLAG in _words(_launch(world, ["--name", NAME]))
    _write(world.default, {rc.SETTING_KEY: False})
    assert FLAG not in _words(_launch(world, ["--name", NAME]))


def test_old_or_unknown_claude_gets_no_flag(world):
    _write(world.default, {rc.SETTING_KEY: True})
    for version in ((2, 1, 204), None):
        world.mp.setattr(rc, "_probed_version", lambda v=version: v)
        assert FLAG not in _words(_launch(world, ["--name", NAME]))


def test_profile_config_dir_row_names_the_directory(world):
    _write(world.default, {rc.SETTING_KEY: False})
    _write(world.work, {rc.SETTING_KEY: True})
    args = ["--name", NAME]
    assert rc.add_to_args(args, profile_env={rc.CONFIG_DIR_ENV: str(world.work)}) == [*args, FLAG]
    assert rc.add_to_args(args, profile_env={rc.CONFIG_DIR_ENV: str(world.default)}) == args


def test_launching_on_resets_and_account_default_is_none(world):
    assert rc.current_launch_account() is None
    with rc.launching_on("work"):
        assert rc.current_launch_account() == "work"
    assert rc.current_launch_account() is None


def test_pane_launch_command_declares_the_account_a_create_passes(monkeypatch):
    from src.config import settings

    seen = []
    monkeypatch.setattr(type(settings), "get_agent_command",
                        lambda self, *a, **k: seen.append((rc.current_launch_account(), k.get("remote_control", "n/a"),
                                                           k.get("working_dir"))) or "cmd")
    settings.pane_launch_command("claude", working_dir="/w", claude_account="work")
    settings.pane_launch_command("claude")
    assert seen == [("work", "n/a", "/w"), (None, "n/a", None)]
    assert rc.current_launch_account() is None


@pytest.mark.asyncio
async def test_a_restart_resolves_its_account_before_building_the_command(monkeypatch):
    from src.core.account_switch import restart_account

    calls = {}

    async def fake_resolve(config_path, **kw):
        calls.update(kw)
        return restart_account.AccountPlan("work", chosen=True)

    monkeypatch.setattr(restart_account, "family_of", lambda agent_type: "claude")
    monkeypatch.setattr(restart_account, "resolve", fake_resolve)
    account = await restart_account.account_for_command(
        Path("config.json"), session_uuid="u1", agent_type="claude", requested="work", pinned_box=True, persist=False)
    assert account == "work"
    assert calls == {"session_uuid": "u1", "family": "claude", "requested": "work", "pinned_box": True, "persist": False}
    monkeypatch.setattr(restart_account, "family_of", lambda agent_type: (_ for _ in ()).throw(OSError("no config")))
    assert await restart_account.account_for_command(Path("c"), session_uuid=None, agent_type=None) is None


@pytest.mark.asyncio
async def test_the_early_account_lookup_never_stores_an_account(monkeypatch):
    from src.core.account_switch import restart_account, session_pin

    monkeypatch.setattr(restart_account, "family_of", lambda agent_type: "claude")
    monkeypatch.setattr(session_pin, "require_launchable", lambda *a, **k: None)
    writes = []
    monkeypatch.setattr(restart_account, "persist", lambda *a, **k: writes.append(a))
    for flag in (True, False):
        account = await restart_account.account_for_command(
            Path("config.json"), session_uuid="u1", agent_type="claude", requested="work", pinned_box=True, persist=flag)
        assert account == "work"
    assert writes == []
