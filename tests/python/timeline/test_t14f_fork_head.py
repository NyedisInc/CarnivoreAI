
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import List

import pytest

from src.core.pipeline import plugin_db
from src.core.subagents.reader import read_subagents
from src.core.subagents import files
from src.core.timeline import index_read, plugin, shadow_subagents as sub
from src.core.timeline.reader_shadow import CLASS_AGREE
from tests.helpers import subagent_fixture as fx
from tests.python.timeline import order_matrix as om
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV, append, build_index
from tests.python.timeline.fold_fixtures import assistant, at, call, result, user
from tests.python.timeline.order_matrix import MAIN, Step, end, human, launch_result, sync
from src.core.timeline.extract import extract_line
from tests.python.timeline.t14x_support import Script, of_kind

A, B = "a7777777777777777", "a8888888888888888"
CALL, NESTED = "toolu_F", "toolu_N"


def _fork_launch(call_id: str = CALL) -> List[Step]:
    return [Step(MAIN, "call", ("Agent", call_id), (("subagent_type", "fork"),))]


def _fork_head(agent: str = A, call_id: str = CALL) -> List[Step]:
    return [Step(agent, "fork_ref", (agent,)), Step(agent, "call", ("Agent", call_id), (("subagent_type", "fork"),)),
            Step(agent, "fork_started", (call_id,))]


FORK = human() + _fork_launch() + launch_result(MAIN, CALL, A) + _fork_head() + [Step(A, "reply")] + end(A, "completed", CALL)
FORK_NESTED = (human() + _fork_launch() + launch_result(MAIN, CALL, A) + _fork_head()
               + sync(A, NESTED, "out", {"agentId": B, "status": "completed"}) + end(A, "completed", CALL))


@pytest.mark.parametrize("steps, expect", [(FORK, [(CALL, "completed")]),
                                           (FORK_NESTED, [(CALL, "completed"), (NESTED, "completed")])], ids=["fork", "fork_nested"])
def test_one_run_per_fork_closed_by_mains_notice(steps: List[Step], expect: list) -> None:
    for batched in (False, True):
        rig = om.deliver_all(steps, range(len(steps)), batched=batched)
        assert rig.agents() == sorted(expect)
        fork_runs = [r for r in rig.rows() if r[1] == "agent" and r[3] == CALL]
        assert [(r[0], r[6]) for r in fork_runs] == [(MAIN, MAIN)], "the launch and the end are main's; the fork's file adds neither"


@pytest.mark.parametrize("steps", [FORK, FORK_NESTED], ids=["fork", "fork_nested"])
def test_the_fork_rows_are_the_same_in_every_order_per_line_and_batched(steps: List[Step]) -> None:
    for ms in om.SPACINGS.values():
        clock = om.spaced(steps, ms)
        fork_runs = [r for r in om.deliver_all(steps, range(len(steps)), clock=clock).rows() if r[1] == "agent" and r[3] == CALL]
        assert [(r[0], r[4], r[6]) for r in fork_runs] == [(MAIN, "completed", MAIN)], "one run per fork, closed by main's notice"
        assert om.differing(steps, clock=clock) == {}


def _fork_script(agent: str = A) -> Script:
    return Script(file_key=agent, sidechain=True)


def test_the_copied_head_emits_no_launch_no_result_and_no_end() -> None:
    script = _fork_script()
    head = script.fork_ref(A) + script.call("Agent", CALL, subagent_type="fork") + script.fork_started(CALL)
    assert head == []
    assert of_kind(script.reply(), "reply")


def test_without_the_ref_the_same_records_are_the_files_own() -> None:
    script = _fork_script()
    events = script.call("Agent", CALL, subagent_type="fork") + script.fork_started(CALL)
    assert of_kind(events, "subagent_start") and of_kind(events, "tool_result")


@pytest.mark.parametrize("first", ["reply", "bash_call"])
def test_a_ref_not_followed_by_a_launch_copy_hides_nothing(first: str) -> None:
    script = _fork_script()
    script.fork_ref(A)
    events = script.reply() if first == "reply" else script.call("Bash", "toolu_b", command="ls")
    assert events, "the record after the ref is read as the fork's own"
    assert of_kind(script.call("Agent", NESTED, subagent_type="general-purpose"), "subagent_start")


def test_a_copied_launch_not_answered_next_ends_the_head_there() -> None:
    script = _fork_script()
    assert script.fork_ref(A) + script.call("Agent", CALL, subagent_type="fork") == []
    assert of_kind(script.call("Agent", NESTED, subagent_type="general-purpose"), "subagent_start")


def test_a_user_prompt_after_the_copied_launch_is_the_forks_own() -> None:
    script = _fork_script()
    assert script.fork_ref(A) + script.call("Agent", CALL, subagent_type="fork") == []
    assert of_kind(script.human("own words"), "prompt")
    assert of_kind(script.fork_started(CALL), "tool_result"), "the head is over: a later result of that call is read as the file's own"


def test_a_head_record_teaches_the_context_its_call() -> None:
    script = _fork_script()
    script.fork_ref(A)
    script.call("Agent", CALL, subagent_type="fork")
    script.fork_started(CALL)
    later = of_kind(script.result(CALL), "tool_result")
    assert [e.data["name"] for e in later] == ["Agent"]


@pytest.mark.parametrize("before", ["attachment", "reply"])
def test_a_ref_after_any_other_line_opens_no_head(before: str) -> None:
    script = _fork_script()
    if before == "reply":
        script.reply()
    else:
        script.feed({"type": "attachment", "attachment": {"type": "date_change", "newDate": "2026-01-02"}})
    script.fork_ref(A)
    assert of_kind(script.call("Agent", CALL, subagent_type="fork"), "subagent_start")


def _oversize(script: Script, record: dict) -> list:
    raw = json.dumps(record).encode()
    script.offset += len(raw) + 1
    return extract_line(script.ctx, raw, script.offset, serial="s" * 8, max_bytes=64)


@pytest.mark.parametrize("copied_launch_oversize", [False, True])
def test_an_oversize_head_line_gives_no_event_and_no_result_can_end_a_run(copied_launch_oversize: bool) -> None:
    script = _fork_script()
    script.fork_ref(A)
    started = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": CALL, "content": "x" * 200}]}}
    if copied_launch_oversize:
        assert _oversize(script, {"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 200}]}}) == []
        assert script.fork_started(CALL) == []
    else:
        assert script.call("Agent", CALL, subagent_type="fork") == []
        assert _oversize(script, started) == []
    assert of_kind(script.reply(), "reply"), "the head ended with its result"


def test_a_ref_naming_another_agent_or_after_the_first_record_opens_no_head() -> None:
    other = _fork_script()
    other.fork_ref(B)
    assert of_kind(other.call("Agent", CALL, subagent_type="fork"), "subagent_start")
    late = _fork_script()
    late.reply()
    late.fork_ref(A)
    assert of_kind(late.call("Agent", CALL, subagent_type="fork"), "subagent_start")


def _sidechain(record: dict) -> dict:
    return {**record, "isSidechain": True, "agentId": A, "sessionId": CONV}


def _write_fork_conversation(tmp: Path) -> Path:
    files.reset_caches_for_tests()
    parent = tmp / "proj" / f"{CONV}.jsonl"
    append(parent, [
        user(0, "prompt", origin={"kind": "human"}, promptSource="typed"),
        assistant(1, [call(CALL, "Agent")]),
        result(2, CALL, isAsync=True, agentId=A, status="async_launched"),
        user(60, f"<task-notification><task-id>{A}</task-id><tool-use-id>{CALL}</tool-use-id><status>completed</status></task-notification>",
             origin={"kind": "task-notification"}),
    ])
    folder = parent.with_suffix("") / "subagents"
    folder.mkdir(parents=True)
    (folder / f"agent-{A}.meta.json").write_text(json.dumps({"agentType": "fork", "isFork": True, "description": "fixture",
                                                              "toolUseId": CALL, "spawnDepth": 1}))
    copied_call = assistant(1, [{"type": "tool_use", "id": CALL, "name": "Agent", "input": {"subagent_type": "fork"}}])
    started = user(3, [{"type": "tool_result", "tool_use_id": CALL, "content": [{"type": "text", "text": "Fork started"}]},
                       {"type": "text", "text": "fixture fork directive"}])
    ref = {"type": "fork-context-ref", "agentId": A, "parentSessionId": CONV, "parentLastUuid": "u1", "contextLength": 3}
    fx._write_lines(folder / f"agent-{A}.jsonl", [ref, _sidechain({**copied_call, "parentUuid": None}), _sidechain(started),
                                                   fx.user(A, at(4)), fx.assistant(A, at(50))])
    return parent


def test_the_index_matches_the_old_reader_on_a_fork(tmp_path: Path) -> None:
    parent = _write_fork_conversation(tmp_path)
    state = tmp_path / "state"
    build_index(state, parent)
    support.index_agent_files(state, parent.with_suffix("") / "subagents")
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    old = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    assert [(r.id, r.status, r.end_status) for r in old.subagents] == [(A, "done", "completed")]
    with closing(sqlite3.connect(plugin_db.db_path(state, plugin.TIMELINE))) as conn:
        runs = conn.execute("SELECT f.file_key, t.status, e.file_key FROM threads t JOIN files f ON f.file_id = t.file_id "
                            "LEFT JOIN files e ON e.file_id = t.end_file_id WHERE t.thread_kind = 'agent'").fetchall()
    assert runs == [(MAIN, "completed", MAIN)]
    sub.observe(CONV, parent, old, snapshot, state_dir=state, shadows=shadows)
    assert shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]["classes"] == {CLASS_AGREE: 1}
    assert sub.timeline_answer(index_read.thread_rows(state, CONV))["agents"][CALL]["end"] == "ended:completed"
