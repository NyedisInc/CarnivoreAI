
import copy

import pytest

from src.config.launch_profiles import LaunchProfile
from src.core.agent_families import AGENT_FAMILY_BY_NAME, CLAUDE_SKIP_PROMPTS_SCRIPT
from src.core.config_migration import CURRENT_CONFIG_VERSION, migrate_config_dict
from src.core.launch_profiles.resolve import default_profile
from src.core.launch_profiles.wrapper_view import structured_script
from tests.python.launch_profiles.test_config_migration_v7 import _config, _w


def _profiles(data: dict) -> dict:
    return {p["id"]: p for p in data["launch_profiles"]["profiles"]}


def test_fresh_seed_asks_first_and_offers_a_skip_profile():
    migrated, changed = migrate_config_dict({"agents": {"wrappers": []}}, False, False)
    assert changed
    by_id = _profiles(migrated)
    claude = [p for p in by_id.values() if p["harness"] == "claude"]
    assert [p["id"] for p in claude] == ["claude", "claude-skip-prompts"]
    asking, skipping = by_id["claude"], by_id["claude-skip-prompts"]
    assert asking["default"] is True and skipping["default"] is False
    assert asking["permissions"] == "ask" and asking["custom_command"] is None and asking["flags"] == []
    assert skipping["permissions"] == "skip_all" and skipping["custom_command"] is None
    rendered = structured_script(LaunchProfile.model_validate(asking))
    assert "--permission-mode manual" in rendered and "--dangerously-skip-permissions" not in rendered
    assert "--dangerously-skip-permissions" in structured_script(LaunchProfile.model_validate(skipping))
    assert "label" in skipping and "no prompts" in skipping["label"]


def test_fresh_seed_with_cld_keeps_cld_as_default_and_adds_no_skip_default():
    migrated, _ = migrate_config_dict({"agents": {"wrappers": []}}, True, False)
    by_id = _profiles(migrated)
    assert by_id["cld"]["default"] is True and by_id["claude"]["default"] is False
    assert by_id["claude-skip-prompts"]["default"] is False


def test_existing_current_config_is_unchanged_and_still_skips_prompts():
    data = {"agents": {"wrappers": [_w("claude", "claude", CLAUDE_SKIP_PROMPTS_SCRIPT, default=True)]}}
    seeded, _ = migrate_config_dict(copy.deepcopy(data) | {"config_version": 6}, False, False)
    again, changed = migrate_config_dict(copy.deepcopy(seeded), False, False)
    assert changed is False and again == seeded and seeded["config_version"] == CURRENT_CONFIG_VERSION
    assert seeded["agents"] == data["agents"]
    profile = _profiles(seeded)["claude"]
    assert profile["permissions"] == "skip_all" and profile["default"] is True
    assert list(_profiles(seeded)) == ["claude"]
    assert "--dangerously-skip-permissions" in structured_script(LaunchProfile.model_validate(profile))


def test_existing_v6_full_config_keeps_every_wrapper_and_default():
    before = _config()
    migrated, _ = migrate_config_dict(copy.deepcopy(before), False, False)
    assert migrated["agents"] == before["agents"]
    assert _profiles(migrated)["claude"]["permissions"] == "skip_all"
    assert "claude-skip-prompts" not in _profiles(migrated)


def test_fallback_for_an_install_with_no_claude_profile_still_skips_prompts():
    profile = default_profile([], "claude")
    assert profile.permissions == "skip_all"
    assert AGENT_FAMILY_BY_NAME["claude"].default_script == CLAUDE_SKIP_PROMPTS_SCRIPT


def test_explicit_claude_command_install_is_not_seeded_asking():
    data = {"agents": {"claude_command": "claude --my-flag"}}
    migrated, _ = migrate_config_dict(data, False, False)
    assert "claude-skip-prompts" not in _profiles(migrated)
    assert all(p["permissions"] != "ask" for p in _profiles(migrated).values() if p["harness"] == "claude")
