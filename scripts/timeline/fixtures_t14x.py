
from __future__ import annotations

from typing import Any, Dict, List

NOTICE = "<task-notification><task-id>{task}</task-id><status>{status}</status>{extra}</task-notification>"
PARKED_NOTE = "<note>This agent stopped with background work of its own still running.</note>"
WORKFLOW_LAUNCH = "Workflow launched in background. Task ID: w1fixture\nTranscript dir: /work/example/subagents/workflows/wf_fix1"
SLASH = "<command-message>fixture-cmd is running</command-message>\n<command-name>/fixture-cmd</command-name>"

Rec = Dict[str, Any]


def _tool_result(c: Any, call_id: str, content: str, **fields: Any) -> Rec:
    return c.add("user", message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": call_id, "content": content}]}, **fields)


def t14x_cases(convo: Any, session: str) -> List[Rec]:
    c = convo(session)
    c.prompt("fixture t14x prompt")
    c.call("Agent", "toolu_s1", description="fixture sync", subagent_type="general-purpose", prompt="go")
    _tool_result(c, "toolu_s1", "fixture sync agent output", toolUseResult={"agentId": "a1sync", "status": "completed"})
    c.call("Agent", "toolu_b1", description="fixture background", subagent_type="general-purpose", run_in_background=True)
    _tool_result(c, "toolu_b1", "Async agent launched successfully. agentId: a2bg",
                 toolUseResult={"isAsync": True, "status": "async_launched", "agentId": "a2bg"})
    c.queue("enqueue", NOTICE.format(task="a2bg", status="completed", extra=PARKED_NOTE))
    c.queue("enqueue", NOTICE.format(task="a2bg", status="completed", extra=""))
    c.queue("dequeue")
    c.call("Workflow", "toolu_w1", script="fixture")
    _tool_result(c, "toolu_w1", WORKFLOW_LAUNCH,
                 toolUseResult={"status": "async_launched", "taskType": "local_workflow", "taskId": "w1fixture"})
    c.add("user", message={"role": "user", "content": NOTICE.format(task="w1fixture", status="completed", extra="")},
          origin={"kind": "task-notification"})
    c.call("TodoWrite", "toolu_t1", todos=[{"content": "fixture one", "status": "pending", "activeForm": "one"},
                                           {"content": "fixture two", "status": "in_progress", "activeForm": "two"}])
    _tool_result(c, "toolu_t1", "ok")
    c.call("TaskCreate", "toolu_t2", subject="fixture task", description="fixture", activeForm="making")
    _tool_result(c, "toolu_t2", "Task #7 created successfully: fixture task", toolUseResult={"task": {"id": "7", "subject": "fixture task"}})
    c.call("TaskUpdate", "toolu_t3", taskId="7", status="completed")
    _tool_result(c, "toolu_t3", "ok")
    c.call("Skill", "toolu_k1", skill="fixture-skill")
    _tool_result(c, "toolu_k1", "ok")
    c.call("SendMessage", "toolu_m1", to="fixture-peer", message="fixture message")
    _tool_result(c, "toolu_m1", "sent", toolUseResult={"success": True})
    c.add("user", message={"role": "user", "content": "Continue from where you left off."}, isMeta=True)
    c.say([{"type": "text", "text": "fixture meta reply"}])
    c.add("user", message={"role": "user", "content": SLASH})
    c.say([{"type": "text", "text": "fixture command reply"}])
    return c.records


def t14x_spawner(convo: Any, session: str) -> List[Rec]:
    c = convo(session, sidechain=True, agent="a4spawn", uuid_ns="c0000017")
    c.prompt("fixture nested prompt")
    c.call("Agent", "toolu_n1", description="fixture nested sync", subagent_type="general-purpose", prompt="go")
    c.result("toolu_n1", "fixture nested agent output")
    c.call("Agent", "toolu_n2", description="fixture nested async", subagent_type="general-purpose", run_in_background=True)
    c.result("toolu_n2", "Async agent launched successfully. agentId: a5nest")
    return c.records
