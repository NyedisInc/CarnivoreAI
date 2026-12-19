
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.core.pipeline import plugin_db
from src.core.timeline import index, index_read, plugin
from src.core.timeline.model import TimelineEvent
from tests.python.timeline.t14x_support import CONV, Script, datas

ERROR_TEXT = "<tool_use_error>InputValidationError: Agent failed due to the following issue:\nThe required parameter `prompt` is missing</tool_use_error>"


def _rejected(script: Script, call_id: str, tool: str = "Agent") -> List[TimelineEvent]:
    return script.user([{"type": "tool_result", "tool_use_id": call_id, "content": ERROR_TEXT, "is_error": True}],
                       toolUseResult="InputValidationError: [...]")


def test_a_rejected_agent_call_emits_a_failed_end() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_bad", subagent_type="general-purpose")
    events = _rejected(script, "toolu_bad")
    assert datas(events, "subagent_end") == [{"tool_use_id": "toolu_bad", "status": "failed", "via": "result"}]


def test_a_rejected_task_call_ends_too_and_another_tools_error_does_not() -> None:
    script = Script()
    script.human()
    script.call("Task", "toolu_t")
    assert len(datas(_rejected(script, "toolu_t"), "subagent_end")) == 1
    script.call("Bash", "toolu_b")
    assert datas(_rejected(script, "toolu_b"), "subagent_end") == []


def test_a_rejected_agent_thread_reads_failed_in_the_index(tmp_path: Path) -> None:
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE)
    conv_id = index.conv_id_of(conn, CONV, "claude")
    file_id = index.add_file(conn, conv_id, "/x/main.jsonl", "main", "conversation")
    script = Script()
    for method, args in (("human", ()), ("call", ("Agent", "toolu_bad"))):
        start = script.offset
        index.apply_events(conn, conv_id, file_id, getattr(script, method)(*args), start)
    start = script.offset
    index.apply_events(conn, conv_id, file_id, _rejected(script, "toolu_bad"), start)
    conn.commit()
    threads: List[Dict[str, Any]] = (index_read.thread_rows(tmp_path, CONV) or {"threads": []})["threads"]
    agents = [t for t in threads if t["kind"] == "agent"]
    assert len(agents) == 1 and agents[0]["status"] == "failed" and agents[0]["end_off"] is not None


INTERRUPT_TEXT = "[Request interrupted by user for tool use]"
DENIAL_TEXT = "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it was a file edit, the new_string was NOT written)."
HOOK_TEXT = "PreToolUse:Agent hook error: [python3 /x/hook.py]: Blocked: this call is not allowed"
AUTO_TEXT = "claude-opus-4-8 is temporarily unavailable, so auto mode cannot determine the safety of this action"


def _errored(script: Script, call_id: str, text: str) -> List[TimelineEvent]:
    return script.user([{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": True}], toolUseResult=text)


@pytest.mark.parametrize("text, status", [(INTERRUPT_TEXT, "stopped"), (DENIAL_TEXT, "cancelled"), (HOOK_TEXT, "cancelled"),
                                          (AUTO_TEXT, "cancelled"), (ERROR_TEXT, "failed")])
def test_the_end_status_says_what_happened(text: str, status: str) -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_x")
    assert datas(_errored(script, "toolu_x", text), "subagent_end") == [{"tool_use_id": "toolu_x", "status": status, "via": "result"}]


def test_an_errored_result_that_names_an_agent_is_the_sync_ends_not_a_second_end() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_x")
    events = script.user([{"type": "tool_result", "tool_use_id": "toolu_x", "content": INTERRUPT_TEXT, "is_error": True}],
                         toolUseResult={"agentId": "a1", "status": "stopped"})
    assert datas(events, "subagent_end") == [{"agent_id": "a1", "tool_use_id": "toolu_x", "status": "stopped", "via": "result"}]


def test_an_errored_result_naming_an_agent_with_a_non_end_status_still_ends_the_call() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_odd", subagent_type="general-purpose")
    events = script.user([{"type": "tool_result", "tool_use_id": "toolu_odd", "content": ERROR_TEXT, "is_error": True}],
                         toolUseResult={"agentId": "a1", "status": "weird"})
    assert datas(events, "subagent_end") == [{"tool_use_id": "toolu_odd", "status": "failed", "via": "result"}]


def test_an_errored_result_that_sync_ends_will_end_gets_one_end_only() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_done", subagent_type="general-purpose")
    events = script.user([{"type": "tool_result", "tool_use_id": "toolu_done", "content": ERROR_TEXT, "is_error": True}],
                         toolUseResult={"agentId": "a1", "status": "failed"})
    assert len(datas(events, "subagent_end")) == 1
