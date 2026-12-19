
import asyncio

from src.core.claude_resume_argv import ProcessRow
from src.core.sessions import foreground_family

PANE = {"pid": 100, "pane_current_command": "zsh"}
SHELL = ProcessRow(100, 1, "/bin/zsh -l")


def _measure(rows):
    return asyncio.run(foreground_family.measure(PANE, lambda: rows))


def test_codex_with_a_claude_child_is_codex():
    assert _measure([SHELL, ProcessRow(200, 100, "/x/bin/codex --yolo"), ProcessRow(300, 200, "claude -p hello")]) == "codex"


def test_codex_through_its_node_launcher_with_a_claude_child_is_codex():
    rows = [SHELL, ProcessRow(200, 100, "node /x/bin/codex"), ProcessRow(300, 200, "/x/vendor/codex"), ProcessRow(400, 300, "claude -p hi")]
    assert _measure(rows) == "codex"


def test_antigravity_with_a_claude_child_keeps_the_record():
    assert _measure([SHELL, ProcessRow(200, 100, "/x/bin/agy --yolo"), ProcessRow(300, 200, "claude -p hello")]) is None


def test_another_manifest_agent_with_a_claude_child_keeps_the_record():
    assert _measure([SHELL, ProcessRow(200, 100, "node /x/bin/gemini"), ProcessRow(300, 200, "claude -p hello")]) is None


def test_claude_with_a_codex_child_is_claude():
    assert _measure([SHELL, ProcessRow(200, 100, "claude --chrome"), ProcessRow(300, 200, "codex exec x")]) == "claude"


def test_claude_under_a_shell_and_a_wrapper_is_claude():
    rows = [SHELL, ProcessRow(150, 100, "/bin/zsh -c wrapper"), ProcessRow(200, 150, "/u/.local/bin/claude --chrome")]
    assert _measure(rows) == "claude"


def test_two_agents_of_different_families_at_the_same_depth_keep_the_record():
    assert _measure([SHELL, ProcessRow(200, 100, "claude"), ProcessRow(201, 100, "codex")]) is None


def test_two_agents_of_one_family_at_the_same_depth_are_that_family():
    assert _measure([SHELL, ProcessRow(200, 100, "claude"), ProcessRow(201, 100, "claude -p x")]) == "claude"


def test_no_agent_found_and_an_unreadable_table_are_no_answer():
    assert _measure([SHELL, ProcessRow(200, 100, "vim notes.txt")]) is None
    assert asyncio.run(foreground_family.measure(PANE, lambda: None)) is None


def test_a_profile_edited_to_another_family_then_restarted_reads_the_running_family():
    from src.core.sessions import guarded_paste

    running = _measure([SHELL, ProcessRow(200, 100, "codex --yolo")])
    assert guarded_paste.declared_family("edited-profile", "claude", "launched", running) == "codex"
    child_only = _measure([SHELL, ProcessRow(200, 100, "agy"), ProcessRow(300, 200, "claude -p x")])
    assert guarded_paste.declared_family("antigravity", "custom", "launched", child_only) != "claude"
