
from __future__ import annotations

import asyncio
import importlib
import json
import sys
from pathlib import Path
from typing import List, Sequence

_RTK_DIR = Path(__file__).resolve().parents[3] / "packages" / "cplugs" / "rtk"
if str(_RTK_DIR) not in sys.path:
    sys.path.insert(0, str(_RTK_DIR))
sys.modules.setdefault("cplug_sdk", importlib.import_module("src.plugins.sdk_py"))

import rtk_main  # noqa: E402
import rtk_ops  # noqa: E402
from src.plugins.sdk_py.testing import FakeHost, attach  # noqa: E402


def _make_fake_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    (home / ".gemini" / "config" / "plugins").mkdir(parents=True)
    (home / ".carnivore" / "accounts" / "claude-acct").mkdir(parents=True)
    (home / ".carnivore" / "accounts" / "codex-acct").mkdir(parents=True)

    (home / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}), encoding="utf-8")
    (home / ".claude" / "CLAUDE.md").write_text("# rules\n", encoding="utf-8")
    (home / ".carnivore" / "accounts" / "claude-acct" / "CLAUDE.md").symlink_to(home / ".claude" / "CLAUDE.md")

    (home / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}), encoding="utf-8")
    (home / ".codex" / "AGENTS.md").write_text("# agents\n", encoding="utf-8")
    (home / ".carnivore" / "accounts" / "codex-acct" / "hooks.json").write_text(
        json.dumps({"hooks": {"PostToolUse": [{"matcher": "mcp__.*", "hooks": [{"type": "command", "command": "keep-me"}]}]}}),
        encoding="utf-8",
    )
    (home / ".gemini" / "settings.json").write_text(json.dumps({"hooks": {"BeforeTool": []}}), encoding="utf-8")
    return home


def _fake_runner_factory(home: Path, calls: List[List[str]]):
    rtk_path = home / ".cargo" / "bin" / "rtk"

    def run_cmd(argv: Sequence[str], _timeout: int = 30) -> rtk_ops.CmdResult:
        cmd = [str(a) for a in argv]
        calls.append(cmd)
        if cmd[0].endswith("cargo") and cmd[1] == "install":
            rtk_path.parent.mkdir(parents=True, exist_ok=True)
            rtk_path.write_text("fake", encoding="utf-8")
            return rtk_ops.CmdResult(ok=True, returncode=0, stdout="Installed rtk 1.2.1", stderr="", argv=tuple(cmd))
        if cmd[1:] == ["--version"]:
            return rtk_ops.CmdResult(ok=True, returncode=0, stdout="rtk 1.2.1", stderr="", argv=tuple(cmd))
        if cmd[1:] == ["gain"]:
            sample = (
                "Total commands:    120\n"
                "Input tokens:      50.0K\n"
                "Output tokens:     30.0K\n"
                "Tokens saved:      20.0K (40.0%)\n"
                " 1.  rtk grep                  45   12.0K   75.0%    10ms\n"
            )
            return rtk_ops.CmdResult(ok=True, returncode=0, stdout=sample, stderr="", argv=tuple(cmd))
        if "init" in cmd and "--uninstall" not in cmd:
            if "--codex" in cmd:
                (home / ".codex" / "RTK.md").write_text("# rtk\n", encoding="utf-8")
                (home / ".codex" / "hooks.json").write_text(
                    json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "rtk hook codex"}]}]}}),
                    encoding="utf-8",
                )
            elif "antigravity" in cmd:
                p = home / ".gemini" / "config" / "plugins" / "rtk" / "hooks.json"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(
                    json.dumps({"rtk-rewrite": {"enabled": True, "PreToolUse": [{"matcher": "run_command", "hooks": [{"type": "command", "command": "rtk hook antigravity"}]}]}}),
                    encoding="utf-8",
                )
            elif "--gemini" in cmd:
                (home / ".gemini" / "hooks").mkdir(parents=True, exist_ok=True)
                (home / ".gemini" / "hooks" / "rtk-hook-gemini.sh").write_text("#!/bin/sh\n", encoding="utf-8")
                (home / ".gemini" / "settings.json").write_text(
                    json.dumps({"hooks": {"BeforeTool": [{"matcher": "run_shell_command", "hooks": [{"type": "command", "command": str(home / '.gemini' / 'hooks' / 'rtk-hook-gemini.sh')}]}]}}),
                    encoding="utf-8",
                )
            else:
                (home / ".claude" / "RTK.md").write_text("# rtk\n", encoding="utf-8")
                (home / ".claude" / "settings.json").write_text(
                    json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "rtk hook claude"}]}]}}),
                    encoding="utf-8",
                )
            return rtk_ops.CmdResult(ok=True, returncode=0, stdout="wired", stderr="", argv=tuple(cmd))
        if "--uninstall" in cmd:
            if "--codex" in cmd:
                (home / ".codex" / "RTK.md").unlink(missing_ok=True)
                (home / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}), encoding="utf-8")
            elif "antigravity" in cmd:
                (home / ".gemini" / "config" / "plugins" / "rtk" / "hooks.json").unlink(missing_ok=True)
            elif "--gemini" in cmd:
                (home / ".gemini" / "hooks" / "rtk-hook-gemini.sh").unlink(missing_ok=True)
                (home / ".gemini" / "settings.json").write_text(json.dumps({"hooks": {"BeforeTool": []}}), encoding="utf-8")
            else:
                (home / ".claude" / "RTK.md").unlink(missing_ok=True)
                (home / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": []}}), encoding="utf-8")
            return rtk_ops.CmdResult(ok=True, returncode=0, stdout="uninstalled", stderr="", argv=tuple(cmd))
        return rtk_ops.CmdResult(ok=False, returncode=1, stdout="", stderr="unexpected", argv=tuple(cmd))

    return run_cmd


def test_one_click_setup_wires_and_unwires_all_harnesses_and_accounts(tmp_path: Path) -> None:
    home = _make_fake_home(tmp_path)
    cargo = home / ".cargo" / "bin" / "cargo"
    cargo.parent.mkdir(parents=True)
    cargo.write_text("fake", encoding="utf-8")

    calls: List[List[str]] = []
    runner = _fake_runner_factory(home, calls)

    before = rtk_ops.collect_status(home=home, run_cmd=runner)
    assert before["installed"] is False
    assert before["connected_count"] == 0

    res = rtk_ops.one_click_setup(home=home, run_cmd=runner)
    assert res["ok"] is True
    st = res["status"]
    assert st["installed"] is True
    assert st["version"] == "1.2.1"
    assert st["connected_count"] == 4
    assert st["all_connected"] is True
    assert st["gain"]["summary"]["tokens_saved"] == "20.0K (40.0%)"
    assert (home / ".carnivore" / "accounts" / "claude-acct" / "RTK.md").is_symlink()

    codex_acct = json.loads((home / ".carnivore" / "accounts" / "codex-acct" / "hooks.json").read_text(encoding="utf-8"))
    assert len(codex_acct["hooks"]["PostToolUse"]) == 1
    assert len(codex_acct["hooks"]["PreToolUse"]) == 1

    un = rtk_ops.unwire_harnesses(home=home, run_cmd=runner)
    assert un["ok"] is True
    after = rtk_ops.collect_status(home=home, run_cmd=runner)
    assert after["connected_count"] == 0
    assert not (home / ".carnivore" / "accounts" / "claude-acct" / "RTK.md").exists()
    codex_acct_after = json.loads((home / ".carnivore" / "accounts" / "codex-acct" / "hooks.json").read_text(encoding="utf-8"))
    assert len(codex_acct_after["hooks"]["PostToolUse"]) == 1
    assert "PreToolUse" not in codex_acct_after["hooks"]


def test_rpc_status_route_and_tool_answer_cleanly() -> None:
    attach(rtk_main.plugin, FakeHost())
    tool_resp = asyncio.run(rtk_main.plugin.handle("tools/call", {"name": "rtk_status", "arguments": {}}))
    parsed = json.loads(tool_resp["content"][0]["text"])
    assert parsed["total_harnesses"] == 4
    assert parsed["repo_url"] == rtk_ops.RTK_REPO_URL
