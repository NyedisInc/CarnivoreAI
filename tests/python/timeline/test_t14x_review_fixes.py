
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from src.core.timeline import model, plugin
from src.core.timeline.model import Kind, TimelineEvent
from tests.python.timeline.t14x_support import Script, datas, notice, of_kind
from tests.python.timeline.test_cold_index import _appended, _db, _record, _write

PARKED = "<note>This agent stopped with background work of its own still running.</note>"
CONV = "c0000001-0000-4000-9000-000000000000"


def _thread_status(lines: List[Dict[str, Any]], tmp_path: Path) -> List[tuple]:
    path = tmp_path / f"{CONV}.jsonl"
    data = _write(path, lines)
    conn = _db()
    plugin.TIMELINE.on_events(conn, (_appended(path, data),))
    return conn.execute("SELECT thread_kind, status FROM threads").fetchall()


def _agent_lines(*notices: str) -> List[Dict[str, Any]]:
    head = [
        _record("user", 1, message={"role": "user", "content": "synthetic"}, origin={"kind": "human"}, promptSource="typed"),
        _record("assistant", 2, message={"role": "assistant", "model": "m", "id": "m1", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "id": "t1", "name": "Agent", "input": {"run_in_background": True}}]}),
        _record("user", 3, message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "Async agent launched successfully. agentId: a2"}]},
                toolUseResult={"isAsync": True, "status": "async_launched", "agentId": "a2"}),
    ]
    return head + [_record("queue-operation", 10 + i, operation="enqueue", content=text) for i, text in enumerate(notices)]



def test_a_parked_end_leaves_the_thread_running_and_a_later_real_end_closes_it(tmp_path: Path) -> None:
    parked = notice("a2", "completed", PARKED, "t1")
    real = notice("a2", "failed", "", "t1")
    assert _thread_status(_agent_lines(parked), tmp_path) == [("agent", "running")]
    assert _thread_status(_agent_lines(parked, real), tmp_path) == [("agent", "failed")]


def test_the_newest_end_wins_in_the_index(tmp_path: Path) -> None:
    first, second = notice("a2", "stopped", "", "t1"), notice("a2", "completed", "", "t1")
    assert _thread_status(_agent_lines(first, second), tmp_path) == [("agent", "completed")]



def test_a_harness_prompt_carries_a_closed_shape_and_never_its_text() -> None:
    cases = {"Base directory for this skill: /x\nbody": "skill_body", "<local-command-caveat>c</local-command-caveat>": "caveat",
             "Caveat: the messages below": "caveat", "<system-reminder>r</system-reminder>": "reminder",
             "Continue from where you left off.": "resume", "Output token limit hit. Resume directly": "resume",
             "Run the weekly sweep now": "other", "": "other"}
    for text, shape in cases.items():
        script = Script()
        events = script.user(text or " ", isMeta=True)
        [event] = of_kind(events, "harness_prompt")
        assert event.data["shape"] == shape, text
        assert text.strip() not in json.dumps(event.data) or text.strip() == ""
    assert set(cases.values()) == {"skill_body", "caveat", "reminder", "resume", "other"}



def _agent_result(script: Script, tool: str, result: Dict[str, Any]) -> List[TimelineEvent]:
    script.human()
    script.call(tool, "toolu_s")
    return script.result("toolu_s", "output", result)


def test_the_is_async_guard_keeps_a_launch_out_of_the_ends() -> None:
    events = _agent_result(Script(), "Agent", {"agentId": "a1", "status": "completed", "isAsync": True})
    assert of_kind(events, "subagent_end") == []


def test_the_final_status_guard_keeps_a_launch_status_out_of_the_ends() -> None:
    for result in ({"agentId": "a1", "status": "async_launched"}, {"agentId": "a1", "status": "running"}, {"agentId": "a1"}):
        assert of_kind(_agent_result(Script(), "Agent", result), "subagent_end") == [], result
    assert datas(_agent_result(Script(), "Task", {"agentId": "a1", "status": "completed"}), "subagent_end")[0]["status"] == "completed"


def test_the_agent_tool_guard_keeps_another_tools_result_out_of_the_ends() -> None:
    events = _agent_result(Script(), "SendMessage", {"agentId": "a1", "status": "completed", "success": True})
    assert of_kind(events, "subagent_end") == []



def test_a_custom_slash_commands_prompt_keeps_its_pre_t14x_event_id() -> None:
    script = Script()
    script.human()
    script.reply()
    slash = script.user("<command-message>x is running</command-message>\n<command-name>/my:cmd</command-name>")
    assert [e.kind.value for e in slash] == ["prompt", "command"]
    pre_t14x = TimelineEvent(pos=slash[0].pos, n=0, kind=Kind.PROMPT).id
    assert slash[0].id == pre_t14x and slash[1].n == 1
    assert slash[0].turn == slash[1].turn == script.offset


def test_the_turn_row_takes_its_origin_from_the_prompt_only(tmp_path: Path) -> None:
    lines = [_record("user", 1, message={"role": "user", "content":
                                         "<command-message>x</command-message>\n<command-name>/my:cmd</command-name>"})]
    path = tmp_path / f"{CONV}.jsonl"
    conn = _db()
    plugin.TIMELINE.on_events(conn, (_appended(path, _write(path, lines)),))
    assert conn.execute("SELECT origin, plain FROM turns").fetchall() == [("other_tag", 0)]



def test_an_enqueued_end_is_a_trace_and_a_delivered_one_a_work_event() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_b", run_in_background=True)
    script.result("toolu_b", "Async agent launched successfully. agentId: a2", {"isAsync": True, "status": "async_launched", "agentId": "a2"})
    queued = script.queue("enqueue", notice("a2"))
    delivered = script.user(notice("a2"), origin={"kind": "task-notification"})
    assert [e.level for e in of_kind(queued, "subagent_end")] == [model.LEVEL_TRACE]
    assert [e.level for e in of_kind(delivered, "subagent_end")] == [model.LEVEL_WORK]


def test_a_workflow_folder_in_bg_start_is_an_identifier_or_nothing() -> None:
    script = Script()
    script.human()
    script.call("Workflow", "toolu_w")
    text = "Workflow launched in background. Task ID: w1\nTranscript dir: /p/subagents/workflows/wf_a"
    launch = script.result("toolu_w", text, {"status": "async_launched", "taskType": "local_workflow", "taskId": "w1"})
    assert datas(launch, "bg_start")[0]["workflow"] == "wf_a"
    script.ctx.workflows["w2"] = "x" * 200
    script.call("Workflow", "toolu_w2")
    again = script.result("toolu_w2", "Workflow launched in background. Task ID: w2", {"status": "async_launched", "taskType": "local_workflow", "taskId": "w2"})
    assert "workflow" not in datas(again, "bg_start")[0]
