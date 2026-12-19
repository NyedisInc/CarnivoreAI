
from __future__ import annotations

from tests.python.timeline.t14x_support import Script, datas, of_kind


def test_todo_events_carry_task_id_and_status() -> None:
    script = Script()
    script.human()
    write = script.call("TodoWrite", "t1", todos=[{"content": "a", "status": "pending"}, {"content": "b", "status": "in_progress"},
                                                  {"content": "c", "status": "completed"}])
    assert datas(write, "todo") == [{"op": "write", "count": 3, "pending": 1, "in_progress": 1, "completed": 1,
                                     "statuses": ["pending", "in_progress", "completed"]}]
    create = of_kind(script.call("TaskCreate", "t2", subject="s"), "tool_call")[0]
    made = script.result("t2", "Task #7 created successfully: s", {"task": {"id": "7", "subject": "s"}})
    assert datas(made, "todo") == [{"op": "created", "task_id": "7", "status": "pending"}]
    assert of_kind(made, "todo")[0].parent == create.id
    script.call("TaskCreate", "t3", subject="s")
    from_text = script.result("t3", "Task #9 created successfully: s")
    assert datas(from_text, "todo") == [{"op": "created", "task_id": "9", "status": "pending"}]
    update = script.call("TaskUpdate", "t4", taskId=7, status="completed")
    assert datas(update, "todo") == [{"op": "update", "count": 1, "task_id": "7", "status": "completed"}]
    assert datas(script.call("TaskUpdate", "t5", taskId="7", subject="renamed"), "todo") == [
        {"op": "update", "count": 1, "task_id": "7"}]


def test_a_failed_task_create_gives_no_created_event() -> None:
    script = Script()
    script.human()
    script.call("TaskCreate", "t2", subject="s")
    events = script.user([{"type": "tool_result", "tool_use_id": "t2", "content": "Task #3 failed", "is_error": True}])
    assert of_kind(events, "todo") == []


def test_a_bare_ismeta_record_is_a_harness_prompt_that_changes_no_turn() -> None:
    script = Script()
    script.human()
    script.reply()
    fired = script.user("Continue from where you left off.", isMeta=True)
    assert [(e.kind.value, e.turn) for e in fired] == [("harness_prompt", None)]
    assert fired[0].data == {"chars": len("Continue from where you left off."), "shape": "resume"}
    answer = script.reply()
    assert of_kind(answer, "reply")[0].turn == script.offset
    script.human("again")
    script.call("Skill", "k1")
    script.result("k1")
    body = script.user("Base directory for this skill: /x", isMeta=True, promptSource="system")
    open_turn = script.ctx.turn
    assert [(e.kind.value, e.turn, e.data.get("source")) for e in body] == [("harness_prompt", open_turn, "system")]


def test_delivered_and_command_ismeta_records_are_not_harness_prompts() -> None:
    script = Script()
    peer = script.user("thread t-1 msg m-1 hello", isMeta=True, promptSource="system", origin={"kind": "peer"})
    assert [e.kind.value for e in peer] == ["prompt"]
    assert [e.kind.value for e in script.user("<command-name>/x</command-name>", isMeta=True)] == ["command"]


def test_prompt_typed_and_origin_source() -> None:
    script = Script()
    human = datas(script.human(), "prompt")[0]
    assert (human["origin"], human.get("origin_source"), human.get("typed")) == ("human", "harness", True)
    bare = datas(script.user("plain words"), "prompt")[0]
    assert (bare["origin"], bare.get("origin_source"), bare.get("typed")) == ("human", "text", True)
    guess = datas(script.user("thread t-1 msg m-2\nhello"), "prompt")[0]
    assert (guess["origin"], guess.get("origin_source"), guess.get("typed")) == ("crosstalk", "text", True)
    peer = datas(script.user("hello", isMeta=True, promptSource="system", origin={"kind": "peer"}), "prompt")[0]
    assert (peer["origin"], peer.get("origin_source"), "typed" in peer) == ("crosstalk", "harness", False)
    tag = datas(script.user("<foo>x</foo>"), "prompt")[0]
    assert (tag["origin"], tag.get("origin_source")) == ("other_tag", "text")
    side = datas(Script(sidechain=True).user("agent prompt"), "prompt")[0]
    assert "typed" not in side


def test_a_queued_prompt_is_harness_sourced_and_not_typed() -> None:
    script = Script()
    script.human()
    events = script.feed({"type": "attachment", "attachment": {"type": "queued_command", "prompt": "later words",
                                                               "commandMode": "prompt"}})
    prompt = datas(events, "prompt")[0]
    assert (prompt["origin"], prompt.get("origin_source"), "typed" in prompt) == ("queued", "harness", False)


def test_send_message_result_carries_success() -> None:
    script = Script()
    script.human()
    script.call("SendMessage", "m1", to="peer", message="hi")
    assert datas(script.result("m1", "sent", {"success": True}), "tool_result")[0].get("success") is True
    script.call("SendMessage", "m2", to="peer", message="hi")
    failed = datas(script.result("m2", "refused", {"success": False}), "tool_result")[0]
    assert failed.get("success") is False and failed["ok"] is True
    script.call("Bash", "b1", command="ls")
    assert "success" not in datas(script.result("b1", "x", {"success": True}), "tool_result")[0]


def test_a_skill_call_names_the_skill() -> None:
    script = Script()
    script.human()
    assert datas(script.call("Skill", "k1", skill="my:skill-1"), "tool_call") == [
        {"tool_use_id": "k1", "name": "Skill", "skill": "my:skill-1"}]
    assert "skill" not in datas(script.call("Skill", "k2", skill="two words"), "tool_call")[0]
    assert "skill" not in datas(script.call("Read", "k3", skill="x"), "tool_call")[0]


def test_a_command_message_first_slash_command_has_a_name_and_is_still_a_prompt() -> None:
    script = Script()
    script.human()
    script.reply()
    slash = script.user("<command-message>x is running</command-message>\n<command-name>/my:cmd</command-name>")
    assert [e.kind.value for e in slash] == ["prompt", "command"]
    assert slash[1].data == {"name": "/my:cmd", "part": "invocation", "via": "user"}
    assert slash[0].turn == slash[1].turn == script.offset
    assert slash[0].data["origin"] == "other_tag" and slash[0].data["plain"] is False
    quoted = script.user("see <command-name>/x</command-name> above")
    assert [e.kind.value for e in quoted] == ["prompt"]
    builtin = script.user("<command-name>/mcp</command-name>\n<command-args></command-args>")
    assert [(e.kind.value, e.data["name"]) for e in builtin] == [("command", "/mcp")]
