
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.timeline import agent_meta, files
from src.core.subagents.reader import subagents_dir_for
from tests.python.timeline.exposure_helpers import CONV, append
from tests.python.timeline.fold_fixtures import assistant, result, turn_end, user
from tests.python.timeline.steps_support import answer, calls, tu


def _url(path: str) -> str:
    return f"/api/v1/sessions/ses_1/timeline/{path}"


def _agent_file(main: Path, agent: str, records: List[Dict[str, Any]], meta: Optional[Dict[str, Any]] = None, workflow: Optional[str] = None) -> Path:
    folder = subagents_dir_for(main) / ("" if workflow is None else f"workflows/{workflow}")
    path = folder / f"agent-{agent}.jsonl"
    append(path, records)
    if meta is not None:
        (folder / f"agent-{agent}.meta.json").write_text(json.dumps(meta))
    return path


def _step_id(client: Any, call_id: str, thread: str = "main") -> str:
    params: Dict[str, Any] = {"level": 3, "limit": 500}
    if thread != "main":
        params["thread"] = thread
    else:
        params["after"] = f"{CONV}:main:0:"
    events = client.get(_url("events"), params=params).json()["events"]
    return next(e["id"] for e in events if e["kind"] == "tool_call" and e["data"]["tool_use_id"] == call_id)


def _entry(client: Any, event_id: str) -> Dict[str, Any]:
    return client.get(_url("steps"), params={"ids": event_id}).json()["steps"][0]


def setup_function(_fn: Any) -> None:
    agent_meta.forget()


def test_a_finished_agent_step_names_its_agent_by_the_result(api) -> None:
    client, main = api
    append(main, [user(0, "go"), calls(1, tu("c1", "Agent", description="check it", prompt="p")), answer(5, "c1", "done", agentId="a1")])
    _agent_file(main, "a1", [user(2, "the prompt it was given")])
    entry = _entry(client, _step_id(client, "c1"))
    assert entry["agent"] == {"id": "a1", "thread": "agent:a1"}
    assert client.get(_url(f"steps/{_step_id(client, 'c1')}")).json()["agent"] == {"id": "a1", "thread": "agent:a1"}


def test_a_running_agent_step_is_found_by_the_tool_use_id_in_its_meta_file(api) -> None:
    client, main = api
    append(main, [user(0, "go"), calls(1, tu("c2", "Agent", description="look around", prompt="p"))])
    step = _step_id(client, "c2")
    assert _entry(client, step)["agent"] is None
    _agent_file(main, "a2", [user(2, "look around")], meta={"agentType": "general-purpose", "toolUseId": "c2"})
    got = _entry(client, step)
    assert got["state"] == "running" and got["agent"] == {"id": "a2", "thread": "agent:a2"}
    assert client.get(_url(f"steps/{step}")).json()["agent"] == {"id": "a2", "thread": "agent:a2"}
    append(main, [answer(9, "c2", "finished", agentId="a2")])
    assert _entry(client, step)["agent"] == {"id": "a2", "thread": "agent:a2"}


def test_an_agent_with_another_tool_use_id_is_not_taken_for_it(api) -> None:
    client, main = api
    append(main, [user(0, "go"), calls(1, tu("c3", "Agent", description="x", prompt="p"))])
    _agent_file(main, "other", [user(2, "x")], meta={"agentType": "general-purpose", "toolUseId": "someone_else"})
    assert _entry(client, _step_id(client, "c3"))["agent"] is None


def test_a_background_agent_is_named_by_its_launch_result(api) -> None:
    client, main = api
    append(main, [user(0, "go"), calls(1, tu("c4", "Agent", description="in the background", prompt="p", run_in_background=True)),
                  result(2, "c4", isAsync=True, agentId="bg1", status="async_launched")])
    _agent_file(main, "bg1", [user(3, "in the background")])
    entry = _entry(client, _step_id(client, "c4"))
    assert entry["agent"] == {"id": "bg1", "thread": "agent:bg1"}


def test_a_step_that_is_not_an_agent_carries_no_agent_field(api) -> None:
    client, main = api
    append(main, [user(0, "go"), calls(1, tu("c5", "Read", file_path="/a")), answer(2, "c5", "x")])
    assert "agent" not in _entry(client, _step_id(client, "c5"))


def test_a_nested_agent_is_found_from_the_step_inside_its_parent_agent(api) -> None:
    client, main = api
    append(main, [user(0, "go"), calls(1, tu("c6", "Agent", description="outer", prompt="p"))])
    _agent_file(main, "outer", [user(2, "outer prompt"), calls(3, tu("n1", "Agent", description="inner", prompt="q"))],
                meta={"agentType": "general-purpose", "toolUseId": "c6"})
    _agent_file(main, "inner", [user(4, "inner prompt")], meta={"agentType": "general-purpose", "toolUseId": "n1", "parentAgentId": "outer"})
    inside = _step_id(client, "n1", thread="agent:outer")
    assert _entry(client, inside)["agent"] == {"id": "inner", "thread": "agent:inner"}


def test_workflow_agents_are_listed_and_open_and_a_new_one_shows_after_the_listing_was_cached(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    _agent_file(main, "top", [user(1, "top")])
    assert set(files.agent_files(str(main))) == {"top"}
    _agent_file(main, "w1", [user(2, "workflow agent prompt")], workflow="wf_aaaa-111")
    assert set(files.agent_files(str(main))) == {"top", "w1"}
    got = client.get(_url("events"), params={"thread": "agent:w1", "level": 3}).json()
    assert [e["kind"] for e in got["events"]] == ["prompt"] and got["file_key"] == "w1"
    _agent_file(main, "w2", [user(3, "second")], workflow="wf_aaaa-111")
    assert set(files.agent_files(str(main))) == {"top", "w1", "w2"}


def test_a_workflow_folder_that_is_a_symlink_is_not_followed(api, tmp_path: Path) -> None:
    client, main = api
    append(main, [user(0, "go")])
    elsewhere = tmp_path / "elsewhere"
    append(elsewhere / "agent-evil.jsonl", [user(1, "not ours")])
    root = subagents_dir_for(main) / "workflows"
    root.mkdir(parents=True)
    (root / "wf_link").symlink_to(elsewhere, target_is_directory=True)
    assert files.agent_files(str(main)) == {}


def _long_agent(main: Path, agent: str, turns: int) -> Path:
    pad = "x" * 2000
    records: List[Dict[str, Any]] = []
    for i in range(turns):
        records += [user(i * 3, f"prompt {i} {pad}"), assistant(i * 3 + 1, [{"type": "text", "text": f"reply {i} {pad}"}], msg=f"m{i}", stop="end_turn"), turn_end(i * 3 + 2)]
    return _agent_file(main, agent, records)


def test_a_long_agent_file_opens_on_its_newest_part_and_pages_older_to_the_first_prompt(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    _long_agent(main, "long", 300)
    page = client.get(_url("events"), params={"thread": "agent:long", "from_end": True, "level": 3}).json()
    texts = [e["id"] for e in page["events"]]
    assert page["older"] is not None and page["next"] is not None and 0 < len(texts) < 900
    assert page["events"][-1]["kind"] == "turn_end" or page["events"][-1]["kind"] == "reply"
    seen: List[str] = list(texts)
    older: Optional[str] = page["older"]
    pages = 1
    while older:
        got = client.get(_url("events"), params={"thread": "agent:long", "before": older, "level": 3}).json()
        assert got["events"] and not set(e["id"] for e in got["events"]) & set(seen)
        seen = [e["id"] for e in got["events"]] + seen
        older, pages = got["older"], pages + 1
        assert pages < 50
    forward = client.get(_url("events"), params={"thread": "agent:long", "level": 3, "limit": 500}).json()
    assert seen[:3] == [e["id"] for e in forward["events"]][:3]
    assert pages > 2 and len(seen) >= 900


def test_after_the_newest_page_a_forward_read_continues_where_it_ended(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    path = _long_agent(main, "live", 200)
    page = client.get(_url("events"), params={"thread": "agent:live", "from_end": True, "level": 3}).json()
    append(path, [user(999, "one more prompt")])
    more = client.get(_url("events"), params={"after": page["next"], "level": 3}).json()
    assert [e["kind"] for e in more["events"]] == ["prompt"] and more["reset"] is None


def test_the_newest_window_reads_do_not_apply_to_the_main_thread_or_a_stale_cursor(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    path = _long_agent(main, "g", 200)
    assert client.get(_url("events"), params={"from_end": True}).status_code == 422
    assert client.get(_url("events"), params={"thread": "agent:g", "before": f"{CONV}:main:5:abc"}).status_code == 422
    older = client.get(_url("events"), params={"thread": "agent:g", "from_end": True}).json()["older"]
    path.write_bytes(b"{}\n" * 10)
    assert client.get(_url("events"), params={"thread": "agent:g", "before": older}).status_code == 422


def test_a_short_agent_file_is_one_page_with_nothing_older(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    _agent_file(main, "tiny", [user(1, "the prompt"), assistant(2, [{"type": "text", "text": "the answer"}], stop="end_turn")])
    page = client.get(_url("events"), params={"thread": "agent:tiny", "from_end": True, "level": 3}).json()
    assert page["older"] is None and [e["kind"] for e in page["events"]][0] == "prompt"


def _prompt_page(client: Any) -> Dict[str, Any]:
    return client.get(_url("events"), params={"thread": "agent:small", "from_end": True, "level": 3}).json()


def test_a_small_agent_file_opens_whole_with_its_prompt_and_nothing_older(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    _agent_file(main, "small", [user(1, "the task"), calls(2, tu("b1", "Bash", command="ls")), answer(3, "b1", "one"),
                                calls(4, tu("b2", "Bash", command="pwd")), answer(5, "b2", "two")])
    page = _prompt_page(client)
    assert page["older"] is None and page["events"][0]["kind"] == "prompt"


def _hidden(seq: int, kind: str, size: int) -> Dict[str, Any]:
    stamp = {"uuid": f"h{seq}", "timestamp": f"2026-01-01T00:00:{seq:02d}Z", "sessionId": "c"}
    if kind == "attachment":
        return {"type": "attachment", "attachment": {"type": "instructions", "content": "z" * size}, **stamp}
    return {"type": kind, "blob": "z" * size, **stamp}


def test_a_file_mostly_hidden_records_opens_with_its_prompt_and_nothing_older(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    _agent_file(main, "small", [user(1, "the task"), _hidden(2, "attachment", 200_000), _hidden(3, "api-request-blob", 100_000), _hidden(4, "attachment", 190_000),
                                calls(5, tu("b1", "Bash", command="ls")), answer(6, "b1", "one"), calls(7, tu("b2", "Bash", command="pwd")), answer(8, "b2", "two")])
    page = _prompt_page(client)
    assert page["older"] is None and page["events"][0]["kind"] == "prompt"


def test_a_file_far_over_the_window_of_drawn_lines_still_pages_older(api) -> None:
    from src.core.timeline import agent_pages

    client, main = api
    append(main, [user(0, "go")])
    wide = "y" * (agent_pages.WINDOW_BYTES * 2)
    mid = "m" * (agent_pages.FOLD_BACK_BYTES * 2)
    _agent_file(main, "small", [user(1, "the task"), calls(2, tu("b0", "Bash", command="ls")), answer(3, "b0", mid), calls(4, tu("b1", "Bash", command="ls")), answer(5, "b1", wide),
                                calls(6, tu("b2", "Bash", command="pwd")), answer(7, "b2", "two")])
    assert _prompt_page(client)["older"] is not None


def test_hidden_records_inside_the_window_do_not_shrink_the_drawn_part(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    steps = [r for i in range(60) for r in (calls(10 + 3 * i, tu(f"c{i}", "Bash", command="ls")), answer(11 + 3 * i, f"c{i}", "x" * 6000), _hidden(12 + 3 * i % 40, "attachment", 20_000))]
    _agent_file(main, "small", [user(1, "the task")] + steps)
    page = _prompt_page(client)
    assert page["older"] is not None and sum(1 for e in page["events"] if e["kind"] == "tool_call") >= 25
