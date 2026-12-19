
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from src.core.agy import install

HOOK_SCRIPT = Path(install.__file__).with_name("plugin") / "carnivore_sentence_hook.py"


def _run_hook(payload: dict, *, env_extra: dict[str, str] | None = None) -> dict:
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


def _write_transcript(path: Path, steps: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")


def test_noop_outside_carnivore(tmp_path: Path) -> None:
    transcript = tmp_path / "transcript.jsonl"
    _write_transcript(transcript, [
        {"step_index": 2, "type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore_carnivore"', "ToolName": '"whoami"', "Arguments": "{}"}},
        ]},
        {"step_index": 3, "type": "GENERIC", "status": "DONE", "content": '{"ok": true}\nchecked whoami'},
    ])
    out = _run_hook({"transcriptPath": str(transcript), "artifactDirectoryPath": str(tmp_path), "initialNumSteps": 1})
    assert out == {}


def test_emits_zero_token_user_markdown_once_per_call(tmp_path: Path) -> None:
    transcript = tmp_path / "transcript.jsonl"
    saved = tmp_path / "output.txt"
    saved.write_text('{"huge": true}\nread a session output (Game)\n', encoding="utf-8")

    _write_transcript(transcript, [
        {"step_index": 2, "type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore_carnivore"', "ToolName": '"usage_ledger"', "Arguments": "{}"}},
        ]},
        {"step_index": 3, "type": "GENERIC", "status": "DONE", "content": '{"ok": true}\nran usage ledger'},
        {"step_index": 12, "type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "read_file", "args": {"Path": '"/tmp/x"'}},
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore_carnivore"', "ToolName": '"sessions_list"', "Arguments": "{}"}},
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore_carnivore"', "ToolName": '"session_read_output"', "Arguments": "{}"}},
            {"name": "call_mcp_tool", "args": {
                "ServerName": '"carnivore_carnivore"',
                "ToolName": '"crosstalk_send"',
                "Arguments": json.dumps({"to": "Cv-AppDev", "text": "check   this\nnow"}),
            }},
        ]},
        {"step_index": 13, "type": "GENERIC", "status": "DONE", "content": "file contents"},
        {"step_index": 14, "type": "GENERIC", "status": "DONE", "content": "Created At: 2026-12-15\n{\"sessions\": []}\nlisted sessions"},
        {"step_index": 15, "type": "GENERIC", "status": "DONE", "content": f"The output was large and was saved to: file://{saved}"},
        {"step_index": 16, "type": "GENERIC", "status": "DONE", "content": '{"ok": true}\nsent cross-talk'},
    ])

    payload = {
        "conversationId": "conv-1",
        "transcriptPath": str(transcript),
        "artifactDirectoryPath": str(tmp_path),
        "initialNumSteps": 10,
    }
    first = _run_hook(payload, env_extra={"CARNIVORE_SESSION_ID": "ses_test"})
    steps = first["injectSteps"]
    assert len(steps) == 1
    msg = steps[0]["systemMessage"]
    assert msg["systemMessage"] == ""
    md = msg["metadata"]["user_markdown"]
    assert "ran usage ledger" not in md
    assert md == (
        "/// carnivore: listed sessions  \n"
        "/// carnivore: read a session output (Game)  \n"
        "/// carnivore: cross-talk [to Cv-AppDev]: check this now"
    )

    second = _run_hook(payload, env_extra={"CARNIVORE_SESSION_ID": "ses_test"})
    assert second == {}


def test_formats_errors_truncation_and_pending_steps(tmp_path: Path) -> None:
    transcript = tmp_path / "transcript.jsonl"
    long_sentence = "a" * 200
    _write_transcript(transcript, [
        {"step_index": 1, "type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "mcp__carnivore__session_status", "args": {}},
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore"', "ToolName": '"session_delete"', "Arguments": "{}"}},
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore"', "ToolName": '"whoami"', "Arguments": "{}"}},
        ]},
        {"step_index": 2, "type": "GENERIC", "status": "ERROR", "content": "boom\nfailed: session not found"},
        {"step_index": 3, "type": "GENERIC", "status": "DONE", "content": f"{long_sentence}"},
        {"step_index": 4, "type": "GENERIC", "status": "RUNNING", "content": ""},
    ])
    payload = {"transcriptPath": str(transcript), "artifactDirectoryPath": str(tmp_path), "initialNumSteps": 0}
    first = _run_hook(payload, env_extra={"CARNIVORE_SESSION_ID": "ses_err"})
    lines = first["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"].split("  \n")
    assert lines[0] == "/// carnivore: failed: session not found"
    assert lines[1].startswith("/// carnivore: ")
    assert len(lines[1]) == len("/// carnivore: ") + 140
    assert lines[1].endswith("...")
    assert len(lines) == 2

    _write_transcript(transcript, [
        {"step_index": 1, "type": "PLANNER_RESPONSE", "tool_calls": [
            {"name": "mcp__carnivore__session_status", "args": {}},
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore"', "ToolName": '"session_delete"', "Arguments": "{}"}},
            {"name": "call_mcp_tool", "args": {"ServerName": '"carnivore"', "ToolName": '"whoami"', "Arguments": "{}"}},
        ]},
        {"step_index": 2, "type": "GENERIC", "status": "ERROR", "content": "boom\nfailed: session not found"},
        {"step_index": 3, "type": "GENERIC", "status": "DONE", "content": f"{long_sentence}"},
        {"step_index": 4, "type": "GENERIC", "status": "DONE", "content": '{"id": "1"}\nchecked whoami'},
    ])
    second = _run_hook(payload, env_extra={"CARNIVORE_SESSION_ID": "ses_err"})
    assert second["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"] == "/// carnivore: checked whoami"


def test_install_plugin_deploys_sentence_hook_and_wiring(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    cfg.mkdir(mode=0o700)
    assert install.install_plugin(cfg) == "installed"
    dest = cfg / "plugins" / install.PLUGIN_NAME
    assert (dest / "carnivore_sentence_hook.py").is_file()
    hooks = json.loads((dest / "hooks.json").read_text(encoding="utf-8"))
    assert "carnivore-agy-sentence" in hooks
    assert hooks["carnivore-agy-sentence"]["PreInvocation"][0]["command"].endswith("carnivore_sentence_hook.py")
    assert hooks["carnivore-agy-sentence"]["PostInvocation"][0]["command"].endswith("carnivore_sentence_hook.py")
