
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from src.core.agy import install, state
from src.core.agy.statusline_bridge import render
from src.core.session_token_usage.agy_reader import parse_auto_compact_override, read_agy_usage, usage_from_state

BRIDGE = Path(install.__file__).with_name("statusline_bridge.py")
PAYLOAD = {
    "agent_state": "tool_use", "conversation_id": "c1", "email": "x@example.com", "cycle_mode": "auto",
    "model": {"id": "gemini-4-neon", "display_name": "Gemini 4 Neon (High)", "effort": "high"},
    "context_window": {"total_input_tokens": 100, "total_output_tokens": 20, "context_window_size": 1000,
                       "used_percentage": 12.0, "remaining_percentage": 88.0,
                       "current_usage": {"input_tokens": 90, "cache_read_input_tokens": 30, "output_tokens": 5}},
    "quota": {"gemini-weekly": {"remaining_fraction": 0.5}}, "cost": {"total_usd": 0.25}, "terminal_width": 80,
}


def _run(tmp: Path, payload: dict, pid: str = "4242", *, env_extra: dict | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "AGY_CLI_AUTO_COMPACT_OVERRIDE"}
    if env_extra:
        env.update(env_extra)
    out = subprocess.run([sys.executable, "-I", "-S", str(BRIDGE), str(tmp), pid], input=json.dumps(payload),
                         capture_output=True, text=True, check=True, env=env)
    return out.stdout


def test_bridge_keeps_state_by_pid_and_draws_the_bar(tmp_path):
    bar = _run(tmp_path, PAYLOAD)
    assert "Gemini 4 Neon (High)" in bar and "quota 50%" in bar and " high" not in bar.split("(High)")[1][:6]
    kept = json.loads((tmp_path / "4242.json").read_text())
    assert kept["conversation_id"] == "c1" and "terminal_width" not in kept
    assert (tmp_path / "4242.json").stat().st_mode & 0o777 == 0o600


def test_bridge_never_fails_on_garbage(tmp_path):
    out = subprocess.run([sys.executable, "-I", "-S", str(BRIDGE), str(tmp_path), "../x"], input="not json",
                         capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == "" and not list(tmp_path.iterdir())


def test_status_codes_and_quota():
    assert state.status_code({"agent_state": "tool_use"}) == "busy"
    assert state.status_code({"agent_state": "idle"}) == "idle"
    assert state.status_code({"agent_state": "idle", "task_count": 1}) == "busy"
    assert state.status_code({"agent_state": "idle", "subagents": [{"status": "running"}]}) == "busy"
    assert state.status_code({"agent_state": "idle", "task_count": 0, "subagents": [{"status": "completed"}]}) == "idle"
    assert state.status_code({"agent_state": "working", "tool_confirmation_pending": True}) == "waiting"
    assert state.status_code({"agent_state": "authenticating"}) is None
    assert state.status_code(None) is None
    assert state.quota_exhausted({"quota": {"w": {"remaining_fraction": 0}}})
    assert state.quota_exhausted({"quota": {"w": {"remaining_fraction": 0.4, "disabled": True}}})
    assert not state.quota_exhausted({"quota": {"w": {"remaining_fraction": 0.4}}})


def test_token_usage_reads_the_conversation_state(tmp_path):
    _run(state.state_folder(tmp_path), PAYLOAD)
    usage = read_agy_usage(tmp_path, "c1")
    assert usage.family == "agy" and usage.input_tokens == 100 and usage.output_tokens == 20
    assert usage.context_used_tokens == 120 and usage.context_window_tokens == 1000 and usage.cost_estimate_usd == 0.25
    assert read_agy_usage(tmp_path, "other") is None


def test_install_writes_carnivore_command_and_keeps_other_keys(tmp_path):
    home = tmp_path / "agy"
    home.mkdir(mode=0o700)
    (home / "settings.json").write_text(json.dumps({"trustedWorkspaces": ["/a"]}))
    assert install.install(tmp_path / "state", home) == "installed"
    data = json.loads((home / "settings.json").read_text())
    assert data["trustedWorkspaces"] == ["/a"] and install.SCRIPT_NAME in data["statusLine"]["command"]
    assert (tmp_path / "state" / "bin" / install.SCRIPT_NAME).is_file()
    assert install.install(tmp_path / "state", home) == "unchanged"


def test_install_leaves_the_owners_own_command_and_skips_without_agy(tmp_path):
    home = tmp_path / "agy"
    home.mkdir(mode=0o700)
    (home / "settings.json").write_text(json.dumps({"statusLine": {"command": "~/mine.sh"}}))
    assert install.install(tmp_path / "state", home) == "owner_command"
    assert json.loads((home / "settings.json").read_text())["statusLine"]["command"] == "~/mine.sh"
    assert install.install(tmp_path / "state", tmp_path / "missing") == "no_agy"


def test_render_flags_a_pending_confirmation():
    assert "needs you" in render({"tool_confirmation_pending": True})


def test_install_respects_cloude_agy_home_and_refuses_writes_outside_temp(tmp_path, monkeypatch):
    import pytest
    from src.core.test_write_guard import OutsideTempWriteError

    isolated = tmp_path / "isolated-agy"
    isolated.mkdir(mode=0o700)
    monkeypatch.setenv("CLOUDE_AGY_HOME", str(isolated))
    assert install.default_agy_home() == isolated
    assert install.install(tmp_path / "state") == "installed"
    assert (isolated / "settings.json").is_file()

    outside = Path.home() / ".gemini" / "antigravity-cli"
    if outside.is_dir():
        with pytest.raises(OutsideTempWriteError):
            install.install(tmp_path / "state-outside", outside)


def test_neon_512k_ceiling_derived_from_agy_statusline_payload():
    neon_state = {
        "model": {"id": "Gemini Neon (High)", "display_name": "Gemini Neon (High)", "effort": "high"},
        "context_window": {
            "context_window_size": 1048576,
            "total_input_tokens": 219472,
            "total_output_tokens": 2144155,
            "used_percentage": 42.865625,
            "remaining_percentage": 57.134375,
            "current_usage": {"input_tokens": 5680, "cache_read_input_tokens": 183775, "cache_creation_input_tokens": 0},
        },
    }
    usage = usage_from_state(neon_state)
    assert usage.context_window_tokens == 512_000
    assert usage.context_used_tokens == 219_472
    assert usage.context_remaining_pct == 57.134375


def test_auto_compact_override_400k_active_and_turn_zero(tmp_path):
    turn0 = {
        "agent_state": "idle", "conversation_id": "c400",
        "model": {"id": "Gemini Neon (High)", "display_name": "Gemini Neon (High)", "effort": "high"},
        "context_window": {"context_window_size": 1048576, "total_input_tokens": 0, "used_percentage": 0.0, "remaining_percentage": 100.0},
    }
    _run(state.state_folder(tmp_path), turn0, pid="5001", env_extra={"AGY_CLI_AUTO_COMPACT_OVERRIDE": "400K"})
    usage0 = read_agy_usage(tmp_path, "c400")
    assert usage0 is not None
    assert usage0.context_window_tokens == 400_000
    assert usage0.context_used_tokens == 0

    mid = {
        "model": {"id": "Gemini Neon (High)", "display_name": "Gemini Neon (High)", "effort": "high"},
        "context_window": {
            "context_window_size": 1048576, "total_input_tokens": 200_000,
            "used_percentage": 50.0, "remaining_percentage": 50.0,
            "current_usage": {"input_tokens": 2000, "cache_read_input_tokens": 195_000, "cache_creation_input_tokens": 0},
        },
    }
    usage_mid = usage_from_state(mid)
    assert usage_mid.context_window_tokens == 400_000
    assert usage_mid.context_used_tokens == 200_000


def test_clamped_100pct_and_override_parser():
    at_cap = {
        "context_window": {
            "context_window_size": 1048576, "total_input_tokens": 512_000,
            "used_percentage": 100.0, "remaining_percentage": 0.0,
            "current_usage": {"input_tokens": 500_000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
        },
    }
    usage = usage_from_state(at_cap)
    assert usage.context_window_tokens == 512_000
    assert usage.context_used_tokens == 512_000

    assert parse_auto_compact_override("400K", 1048576) == 400_000
    assert parse_auto_compact_override("400000", 1048576) == 400_000
    assert parse_auto_compact_override("0.4M", 1048576) == 400_000
    assert parse_auto_compact_override("40%", 1_000_000) == 400_000
    assert parse_auto_compact_override("2M", 1048576) == 1048576
    assert parse_auto_compact_override("bogus", 1048576) is None
    assert parse_auto_compact_override("0", 1048576) is None
    assert parse_auto_compact_override("150%", 1048576) is None
