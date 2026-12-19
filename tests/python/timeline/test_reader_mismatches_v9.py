
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from src.core.pipeline import plugin_db
from src.core.timeline import index, index_read, plugin
from src.core.timeline.model import TimelineEvent
from tests.python.timeline.t14x_support import CONV, Script, datas, notice

STOP_MESSAGE = "Successfully stopped task: a1 (fixture agent)"


def _stop_result(script: Script, task: str = "a1", task_type: str = "local_agent", message: Optional[str] = None, error: bool = False) -> List[TimelineEvent]:
    block = {"type": "tool_result", "tool_use_id": f"toolu_stop_{script.n}", "content": "fixture", **({"is_error": True} if error else {})}
    return script.user([block], toolUseResult={"message": message or f"Successfully stopped task: {task} (fixture agent)", "task_id": task, "task_type": task_type})


def _launch(script: Script, call_id: str, agent: str) -> None:
    script.call("Agent", call_id, subagent_type="general-purpose")
    script.result(call_id, f"Async agent launched successfully. agentId: {agent}", {"isAsync": True, "status": "async_launched", "agentId": agent})


class Store:

    def __init__(self, tmp_path: Path, path: str = "/x/main.jsonl") -> None:
        self.dir = tmp_path
        self.conn = plugin_db.open_db(tmp_path, plugin.TIMELINE)
        self.conv_id = index.conv_id_of(self.conn, CONV, "claude")
        self.file_id = index.add_file(self.conn, self.conv_id, path, "main", "conversation")

    def feed(self, script_events: List[Tuple[int, List[TimelineEvent]]]) -> None:
        for start, events in script_events:
            index.apply_events(self.conn, self.conv_id, self.file_id, events, start)
        self.conn.commit()

    def agents(self) -> List[Dict[str, Any]]:
        rows = (index_read.thread_rows(self.dir, CONV, include_inherited=True) or {"threads": []})["threads"]
        return [t for t in rows if t["kind"] == "agent"]


class Recorder:

    def __init__(self) -> None:
        self.script = Script()
        self.pairs: List[Tuple[int, List[TimelineEvent]]] = []

    def do(self, method: str, *args: Any, **kwargs: Any) -> List[TimelineEvent]:
        start = self.script.offset
        events = getattr(self.script, method)(*args, **kwargs)
        self.pairs.append((start, events))
        return events


def _status(store: Store, call_id: str) -> Optional[str]:
    found = [t["status"] for t in store.agents() if t["tool_use_id"] == call_id]
    return found[0] if found else None



def test_a_successful_taskstop_of_an_agent_emits_a_stopped_end() -> None:
    script = Script()
    script.human()
    _launch(script, "toolu_a", "a1")
    assert datas(_stop_result(script), "subagent_end") == [{"agent_id": "a1", "status": "stopped", "via": "taskstop"}]


@pytest.mark.parametrize("kwargs", [{"task_type": "local_bash"}, {"task_type": "local_workflow"}, {"message": "Task a1 is not running"}, {"error": True, "message": "No task found"}])
def test_a_failed_stop_or_another_kind_of_task_ends_no_agent(kwargs: Dict[str, Any]) -> None:
    script = Script()
    script.human()
    _launch(script, "toolu_a", "a1")
    assert datas(_stop_result(script, **kwargs), "subagent_end") == []


def test_taskstop_ends_the_run_in_the_index_and_a_resumed_run_stays_open(tmp_path: Path) -> None:
    rec, store = Recorder(), Store(tmp_path)
    rec.do("human")
    rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
    rec.do("result", "toolu_a", "launched agentId: a1", {"isAsync": True, "status": "async_launched", "agentId": "a1"})
    rec.do("user", [{"type": "tool_result", "tool_use_id": "toolu_stop", "content": "x"}], toolUseResult={"message": STOP_MESSAGE, "task_id": "a1", "task_type": "local_agent"})
    rec.do("call", "Agent", "toolu_b", subagent_type="general-purpose")
    rec.do("result", "toolu_b", "launched agentId: a1", {"isAsync": True, "status": "async_launched", "agentId": "a1"})
    store.feed(rec.pairs)
    assert _status(store, "toolu_a") == "stopped" and _status(store, "toolu_b") == "running"


@pytest.mark.parametrize("stop_first, expected", [(False, "stopped"), (True, "completed")])
def test_the_newest_end_wins_between_a_notice_and_a_taskstop(tmp_path: Path, stop_first: bool, expected: str) -> None:
    rec, store = Recorder(), Store(tmp_path)
    rec.do("human")
    rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
    rec.do("result", "toolu_a", "launched agentId: a1", {"isAsync": True, "status": "async_launched", "agentId": "a1"})
    stop = ("user", [{"type": "tool_result", "tool_use_id": "toolu_stop", "content": "x"}])
    stop_kw = {"toolUseResult": {"message": STOP_MESSAGE, "task_id": "a1", "task_type": "local_agent"}}
    done = ("user", notice("a1", "completed", tool_use="toolu_a"))
    done_kw = {"origin": {"kind": "task-notification"}}
    for (method, content), kw in ((stop, stop_kw), (done, done_kw)) if stop_first else ((done, done_kw), (stop, stop_kw)):
        rec.do(method, content, **kw)
    store.feed(rec.pairs)
    assert _status(store, "toolu_a") == expected



def _abandoned(events: List[TimelineEvent]) -> List[Dict[str, Any]]:
    return datas(events, "subagent_end")


def test_a_typed_prompt_after_an_unanswered_agent_call_ends_it_abandoned() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_lost", subagent_type="general-purpose")
    assert _abandoned(script.human("next")) == [{"tool_use_id": "toolu_lost", "status": "abandoned", "via": "moved_on"}]


def test_a_call_at_the_end_of_the_file_stays_open_and_a_sibling_block_of_its_own_message_moves_nothing() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_pending", subagent_type="general-purpose")
    sibling = script.feed({"type": "assistant", "message": {"role": "assistant", "model": "m", "id": "msg_toolu_pending", "stop_reason": "tool_use",
                                                              "content": [{"type": "text", "text": "same message"}]}})
    assert _abandoned(sibling) == []


def test_a_turn_duration_ends_an_unanswered_call() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_b", subagent_type="general-purpose")
    duration = script.feed({"type": "system", "subtype": "turn_duration", "durationMs": 5})
    assert _abandoned(duration) == [{"tool_use_id": "toolu_b", "status": "abandoned", "via": "moved_on"}]


def test_another_assistant_message_alone_never_ends_an_unanswered_call() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_a", subagent_type="general-purpose")
    assert _abandoned(script.reply("the model went on")) == []
    assert _abandoned(script.human("next")) == [{"tool_use_id": "toolu_a", "status": "abandoned", "via": "moved_on"}]


def test_an_answered_call_a_tool_result_a_notice_and_a_sidechain_line_do_not_end_a_pending_call() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_wait", subagent_type="general-purpose")
    assert _abandoned(script.result("toolu_other", "ok")) == []
    assert _abandoned(script.user(notice("a9", "completed"), origin={"kind": "task-notification"})) == []
    assert _abandoned(script.feed({"type": "assistant", "isSidechain": True, "message": {"role": "assistant", "model": "m", "id": "msg_inline", "stop_reason": "end_turn",
                                                                                        "content": [{"type": "text", "text": "a sub-agent's own line"}]}})) == []
    assert _abandoned(script.user("a sub-agent's own prompt", isSidechain=True, origin={"kind": "human"}, promptSource="typed")) == []


def test_an_answered_launch_is_never_abandoned() -> None:
    script = Script()
    script.human()
    _launch(script, "toolu_launched", "a9")
    assert _abandoned(script.human("next")) == []


def test_the_abandoned_thread_reads_abandoned_and_a_later_result_still_ends_it_for_real(tmp_path: Path) -> None:
    rec, store = Recorder(), Store(tmp_path)
    rec.do("human")
    rec.do("call", "Agent", "toolu_lost", subagent_type="general-purpose")
    rec.do("human", "next")
    store.feed(rec.pairs)
    assert _status(store, "toolu_lost") == "abandoned"
    late = Recorder()
    late.script.offset = rec.script.offset
    late.script.n = rec.script.n
    late.script.ctx = rec.script.ctx
    late.do("result", "toolu_lost", "done", {"agentId": "a5", "status": "completed", "agentType": "general-purpose"})
    store.feed(late.pairs)
    assert _status(store, "toolu_lost") == "completed"



def test_an_old_format_task_result_with_a_duration_and_no_agent_id_ends_completed() -> None:
    script = Script()
    script.human()
    script.call("Task", "toolu_old", subagent_type="general-purpose")
    ended = _abandoned(script.result("toolu_old", "summary", {"content": [{"type": "text", "text": "x"}], "totalDurationMs": 1200, "totalTokens": 5}))
    assert ended == [{"tool_use_id": "toolu_old", "status": "completed", "via": "result"}]


@pytest.mark.parametrize("result", [{"content": [], "totalDurationMs": 1, "agentId": "a1"}, {"content": [], "totalDurationMs": 1, "status": "async_launched"},
                                    {"content": []}, {"isAsync": True, "totalDurationMs": 1}])
def test_a_result_that_names_an_agent_or_is_not_a_finished_summary_is_not_an_inline_end(result: Dict[str, Any]) -> None:
    script = Script()
    script.human()
    script.call("Task", "toolu_old", subagent_type="general-purpose")
    assert [e for e in _abandoned(script.result("toolu_old", "summary", result)) if e.get("via") == "result" and e.get("status") == "completed" and not e.get("agent_id")] == []



def test_the_copies_of_one_launch_in_two_files_share_the_best_end(tmp_path: Path) -> None:
    full, short = Recorder(), Recorder()
    for rec in (full, short):
        rec.do("human")
        rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
        rec.do("result", "toolu_a", "launched agentId: a1", {"isAsync": True, "status": "async_launched", "agentId": "a1"})
    full.do("user", notice("a1", "completed", tool_use="toolu_a"), origin={"kind": "task-notification"})
    store = Store(tmp_path, "/x/full.jsonl")
    store.feed(short.pairs)
    copy = Store.__new__(Store)
    copy.dir, copy.conn, copy.conv_id = store.dir, store.conn, store.conv_id
    copy.file_id = index.add_file(store.conn, store.conv_id, "/x/other-spelling.jsonl", "main", "conversation")
    copy.feed(full.pairs)
    rows = [t for t in store.agents() if t["tool_use_id"] == "toolu_a"]
    assert len(rows) == 2 and {t["status"] for t in rows} == {"completed"}


def test_two_copies_that_both_run_stay_running(tmp_path: Path) -> None:
    rec = Recorder()
    rec.do("human")
    rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
    rec.do("result", "toolu_a", "launched agentId: a1", {"isAsync": True, "status": "async_launched", "agentId": "a1"})
    one = Store(tmp_path, "/x/one.jsonl")
    one.feed(rec.pairs)
    two = Store.__new__(Store)
    two.dir, two.conn, two.conv_id = one.dir, one.conn, one.conv_id
    two.file_id = index.add_file(one.conn, one.conv_id, "/x/two.jsonl", "main", "conversation")
    two.feed(rec.pairs)
    assert {t["status"] for t in one.agents() if t["tool_use_id"] == "toolu_a"} == {"running"}
