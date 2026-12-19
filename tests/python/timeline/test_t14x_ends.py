
from __future__ import annotations

from tests.python.timeline.t14x_support import Script, datas, notice, of_kind

WORKFLOW_TEXT = "Workflow launched in background. Task ID: w1\nTranscript dir: /p/subagents/workflows/wf_a"
PARKED = "<note>This agent stopped with background work of its own still running.</note>"


def _launched_agent(script: Script, call_id: str = "toolu_b", agent: str = "a2") -> None:
    script.call("Agent", call_id, subagent_type="general-purpose")
    script.result(call_id, f"Async agent launched successfully. agentId: {agent}",
                  {"isAsync": True, "status": "async_launched", "agentId": agent})


def test_a_synchronous_agent_result_is_an_end() -> None:
    script = Script()
    script.human()
    call = of_kind(script.call("Agent", "toolu_1", subagent_type="general-purpose"), "tool_call")[0]
    events = script.result("toolu_1", "agent output", {"agentId": "a1", "status": "completed"})
    ends = of_kind(events, "subagent_end")
    assert [e.data for e in ends] == [{"agent_id": "a1", "tool_use_id": "toolu_1", "status": "completed", "via": "result"}]
    assert ends[0].parent == call.id


def test_an_async_launch_result_is_not_an_end() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_b")
    events = script.result("toolu_b", "Async agent launched successfully. agentId: a2",
                           {"isAsync": True, "status": "async_launched", "agentId": "a2"})
    assert of_kind(events, "subagent_end") == [] and of_kind(events, "bg_end") == []


def test_a_notice_that_exists_only_as_an_enqueue_ends_the_agent_and_the_parked_note_is_kept() -> None:
    script = Script()
    script.human()
    _launched_agent(script)
    parked = script.queue("enqueue", notice("a2", extra=PARKED))
    plain = script.queue("enqueue", notice("a2"))
    assert [e.kind.value for e in parked] == ["queue", "subagent_end"]
    assert datas(parked, "subagent_end") == [{"agent_id": "a2", "status": "completed", "via": "enqueue", "parked": True}]
    assert datas(plain, "subagent_end") == [{"agent_id": "a2", "status": "completed", "via": "enqueue"}]


def test_an_enqueued_notice_of_an_unseen_task_is_a_background_end_with_no_kind() -> None:
    script = Script()
    script.human()
    events = script.queue("enqueue", notice("zz9"))
    assert datas(events, "bg_end") == [{"task_id": "zz9", "status": "completed", "via": "enqueue"}]


def test_a_typed_message_that_only_quotes_a_notice_is_not_an_end() -> None:
    script = Script()
    script.human()
    events = script.queue("enqueue", "please explain " + notice("a2"))
    assert of_kind(events, "subagent_end") == [] and of_kind(events, "bg_end") == []


def test_one_block_naming_several_tasks_ends_each() -> None:
    script = Script()
    script.human()
    text = "<task-notification><task-id>x1</task-id><task-id>x2</task-id><status>stopped</status></task-notification>"
    events = script.user(text, origin={"kind": "task-notification"})
    assert [(e.kind.value, e.data.get("task_id")) for e in events] == [
        ("bg_end", "x1"), ("bg_end", "x2"), ("notice", "x1")]


def test_a_delivered_notice_carries_the_parked_flag() -> None:
    script = Script()
    script.human()
    _launched_agent(script)
    events = script.user(notice("a2", extra=PARKED), origin={"kind": "task-notification"})
    assert datas(events, "subagent_end") == [
        {"agent_id": "a2", "status": "completed", "via": "notification", "parked": True}]


def test_a_nested_agents_bare_tool_result_is_an_end() -> None:
    script = Script(file_key="a9", sidechain=True)
    script.user("fixture nested prompt")
    script.call("Agent", "toolu_n1")
    done = script.result("toolu_n1", "nested output")
    script.call("Agent", "toolu_n2")
    launch = script.result("toolu_n2", "Async agent launched successfully. agentId: a5")
    assert datas(done, "subagent_end") == [{"tool_use_id": "toolu_n1", "via": "result"}]
    assert {e.thread for e in of_kind(done, "subagent_end")} == {"agent:a9"}
    assert of_kind(launch, "subagent_end") == []


def test_a_main_file_result_with_no_tool_use_result_is_not_a_bare_end() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_n1")
    assert of_kind(script.result("toolu_n1", "output"), "subagent_end") == []


def test_a_workflow_launch_names_its_folder_and_its_terminal_notice_ends_it() -> None:
    script = Script()
    script.human()
    script.call("Workflow", "toolu_w")
    launch = script.result("toolu_w", WORKFLOW_TEXT, {"status": "async_launched", "taskType": "local_workflow", "taskId": "w1"})
    assert datas(launch, "bg_start") == [{"task_id": "w1", "tool_use_id": "toolu_w", "bg_kind": "workflow", "workflow": "wf_a"}]
    ended = script.user(notice("w1"), origin={"kind": "task-notification"})
    assert datas(ended, "bg_end") == [{"task_id": "w1", "bg_kind": "workflow", "status": "completed", "via": "notification",
                                       "workflow": "wf_a"}]
    running = script.user(notice("w1", status="running"), origin={"kind": "task-notification"})
    assert "workflow" not in datas(running, "bg_end")[0]


def test_a_notice_with_diagnostics_names_its_workflow_without_a_launch() -> None:
    script = Script()
    script.human()
    journal = "<diagnostics>/p/subagents/workflows/wf_b/journal.jsonl</diagnostics>"
    events = script.user(notice("w2", status="failed", extra=journal), origin={"kind": "task-notification"})
    assert datas(events, "bg_end") == [{"task_id": "w2", "status": "failed", "via": "notification", "workflow": "wf_b"}]
    two = "<diagnostics>/p/workflows/wf_c/journal.jsonl /p/workflows/wf_d/journal.jsonl</diagnostics>"
    more = script.user(notice("w3", extra=two), origin={"kind": "task-notification"})
    assert [d.get("workflow") for d in datas(more, "bg_end")] == ["wf_c", "wf_d"]
