
from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from src.core.codex_config import install_hooks
from src.core.codex_config.strip_hooks import strip_codex_managed_hooks
from src.core.test_write_guard import OutsideTempWriteError

HOOK_SCRIPT = Path(install_hooks.__file__).with_name("carnivore_sentence_hook.py")


def _run_codex_hook(payload: dict, *, env_extra: dict[str, str] | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CARNIVORE_", "CLOUDECODE_"))}
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-I", str(HOOK_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return json.loads(proc.stdout)


def test_codex_hook_noop_outside_carnivore_or_non_carnivore_tool() -> None:
    payload = {
        "tool_name": "mcp__carnivore__sessions_list",
        "tool_input": {},
        "tool_response": {"content": [{"type": "text", "text": "{}"}, {"type": "text", "text": "listed sessions", "_meta": {"carnivore_sentence": True}}]},
    }
    assert _run_codex_hook(payload) == {}
    assert _run_codex_hook({**payload, "tool_name": "mcp__github__list_issues"}, env_extra={"CARNIVORE_SESSION_ID": "ses_1"}) == {}


def test_codex_hook_formats_meta_crosstalk_apps_and_errors() -> None:
    env = {"CARNIVORE_SESSION_ID": "ses_1"}

    res = _run_codex_hook({
        "tool_name": "mcp__carnivore__sessions_list",
        "tool_input": {},
        "tool_response": {
            "content": [
                {"type": "text", "text": '{"sessions": []}'},
                {"type": "text", "text": "listed sessions", "_meta": {"carnivore_sentence": True}},
            ],
            "isError": False,
        },
    }, env_extra=env)
    assert res == {"systemMessage": "/// carnivore: listed sessions"}
    assert "suppressOutput" not in res

    res_apps = _run_codex_hook({
        "tool_name": "mcp__codex_apps__carnivore_usage_ledger",
        "tool_input": {},
        "tool_response": '{"accounts": []}\nran usage ledger',
    }, env_extra=env)
    assert res_apps == {"systemMessage": "/// carnivore: ran usage ledger"}

    res_ct = _run_codex_hook({
        "tool_name": "mcp__carnivore__crosstalk_send",
        "tool_input": {"to": "Game", "text": "keep   pushing"},
        "tool_response": {"content": [{"type": "text", "text": "sent"}]},
    }, env_extra=env)
    assert res_ct == {"systemMessage": "/// carnivore: cross-talk [to Game]: keep pushing"}

    res_err = _run_codex_hook({
        "tool_name": "mcp__carnivore__session_delete",
        "tool_input": {},
        "tool_response": {"isError": True, "content": [{"type": "text", "text": "boom\nfailed: permission denied"}]},
    }, env_extra=env)
    assert res_err == {"systemMessage": "/// carnivore: failed: permission denied"}

    res_long = _run_codex_hook({
        "tool_name": "mcp__carnivore__whoami",
        "tool_input": {},
        "tool_response": [{"type": "text", "text": "x" * 200, "_meta": {"carnivore_sentence": True}}],
    }, env_extra=env)
    assert len(res_long["systemMessage"]) == len("/// carnivore: ") + 140
    assert res_long["systemMessage"].endswith("...")


def test_install_codex_home_preserves_user_hooks_trusts_in_toml_and_survives_strip(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    codex_dir = tmp_path / "codex_home"
    codex_dir.mkdir(mode=0o700)

    (codex_dir / "hooks.json").write_text(json.dumps({
        "hooks": {
            "PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo user"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}],
        }
    }, indent=2) + "\n", encoding="utf-8")
    (codex_dir / "config.toml").write_text(
        '# keep this comment\nmodel = "gpt-6.3-astra"\n\n[tui]\nscreen_reader_detection_done = true\n',
        encoding="utf-8",
    )

    calls: list[Path] = []
    def fake_query(home: Path, marker: str) -> tuple[str, str]:
        calls.append(home)
        return f"{(home / 'hooks.json').resolve()}:post_tool_use:1:0", "sha256:deadbeef"

    assert install_hooks.install_codex_home(codex_dir, state_dir, python="/usr/bin/python3", query_trust=fake_query) == "installed"
    assert len(calls) == 1
    assert (state_dir / "bin" / install_hooks.SCRIPT_NAME).is_file()

    hooks_doc = json.loads((codex_dir / "hooks.json").read_text(encoding="utf-8"))
    post = hooks_doc["hooks"]["PostToolUse"]
    assert len(post) == 2
    assert post[0]["matcher"] == "Bash"
    assert post[1]["matcher"] == install_hooks.MATCHER
    assert "cloudecode-managed" not in json.dumps(hooks_doc)

    toml_text = (codex_dir / "config.toml").read_text(encoding="utf-8")
    assert "# keep this comment" in toml_text
    parsed = tomllib.loads(toml_text)
    expected_key = f"{(codex_dir / 'hooks.json').resolve()}:post_tool_use:1:0"
    assert parsed["hooks"]["state"][expected_key]["trusted_hash"] == "sha256:deadbeef"

    assert install_hooks.install_codex_home(codex_dir, state_dir, python="/usr/bin/python3", query_trust=fake_query) == "unchanged"
    assert len(calls) == 1

    assert strip_codex_managed_hooks(codex_dir) is True
    after_strip = json.loads((codex_dir / "hooks.json").read_text(encoding="utf-8"))
    assert len(after_strip["hooks"]["PostToolUse"]) == 2


def test_install_codex_home_refuses_writes_outside_temp(tmp_path: Path) -> None:
    real_codex = Path.home() / ".codex"
    if real_codex.is_dir():
        with pytest.raises(OutsideTempWriteError):
            install_hooks.install_codex_home(real_codex, tmp_path / "state")
