
from __future__ import annotations

import pytest

from src.core.timeline import step_kinds as sk


@pytest.mark.parametrize("name,kind", [
    ("Read", "read"), ("Edit", "edit"), ("MultiEdit", "edit"), ("NotebookEdit", "edit"), ("Write", "write"), ("Bash", "command"),
    ("Monitor", "command"), ("Grep", "search"), ("Glob", "search"), ("WebFetch", "web"), ("WebSearch", "web"), ("Agent", "agent"),
    ("Task", "agent"), ("TodoWrite", "task"), ("mcp__carnivore__task_manager_update", "task"), ("mcp__carnivore__crosstalk_reply", "message"),
    ("SendMessage", "message"), ("AskUserQuestion", "question"), ("Skill", "skill"), ("ExitPlanMode", "other"), ("mcp__x__y_z", "other"),
    ("mcp__claude-in-chrome__navigate", "browser"), ("mcp__Claude_in_Chrome__tabs_context_mcp", "browser"), ("mcp__playwright__browser_click", "browser"),
    ("mcp__carnivore__session_send_message", "message"),
    ("mcp__remote-devices__Claude_Browser__navigate", "browser"), ("mcp__chromium__open", "browser"), ("mcp__selenium__click", "browser"),
    ("mcp__plugin_playwright_playwright__browser_click", "browser"), ("mcp__puppeteer__goto", "browser"), ("mcp__firefox__open", "browser"),
    ("mcp__filebrowser__list", "other"), ("mcp__browser-history__search", "other"),
])
def test_kind_of_one_table(name: str, kind: str) -> None:
    assert sk.kind_of(name) == kind


def test_targets_are_short_and_readable() -> None:
    assert sk.target_of("Read", {"file_path": "/work/proj/src/app.py"}, None) == "app.py"
    assert sk.target_of("Read", {"file_path": "/work/proj/src/app.py"}, "/work/proj", relative=True) == "src/app.py"
    assert sk.target_of("Read", {"file_path": "/elsewhere/app.py"}, "/work/proj", relative=True) == "/elsewhere/app.py"
    assert sk.target_of("Bash", {"command": "ls -la\nrm x"}, None) == "ls -la"
    assert sk.target_of("Bash", {"command": "", "description": "list files"}, None) == "list files"
    assert sk.target_of("Grep", {"pattern": "def main"}, None) == "def main"
    assert sk.target_of("WebFetch", {"url": "https://example.com/docs/page?token=zzz#x"}, None) == "example.com/docs/page"
    assert sk.target_of("Agent", {"description": "check the tests"}, None) == "check the tests"
    assert sk.target_of("mcp__carnivore__task_manager_update", {"item": 42}, None) == "item 42"
    assert sk.target_of("mcp__carnivore__task_manager_add", {"title": "Fix the thing", "item": 3}, None) == "Fix the thing"
    assert sk.target_of("mcp__carnivore__crosstalk_send", {"to": "orchestrator"}, None) == "orchestrator"
    assert sk.target_of("AskUserQuestion", {"questions": [{"question": "which way?"}]}, None) == "which way?"
    assert sk.target_of("Skill", {"skill": "sme"}, None) == "sme"
    assert sk.target_of("mcp__carnivore__session_events_list", {}, None) == "carnivore: session events list"


def test_a_long_or_odd_input_never_raises_and_is_cut() -> None:
    assert len(sk.target_of("Bash", {"command": "x" * 1000}, None)) <= sk.MAX_TARGET_CHARS
    assert sk.target_of("Read", None, None) == ""
    assert sk.target_of("Read", {"file_path": 7}, None) == ""
    assert sk.target_of("Edit", {"file_path": "/a/b.py"}, 5) == "b.py"
