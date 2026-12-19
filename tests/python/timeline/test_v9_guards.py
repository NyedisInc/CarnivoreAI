
from __future__ import annotations

from typing import Any, Dict, List

from src.core.timeline import extract_moved
from tests.python.timeline.t14x_support import Script, datas

ABANDONED = "abandoned"


def _abandoned(events: List[Any]) -> List[str]:
    return [d["tool_use_id"] for d in datas(events, "subagent_end") if d.get("status") == ABANDONED]


def _sidechain_prompt(script: Script) -> List[Any]:
    return script.user("a sub-agent's own prompt", isSidechain=True, origin={"kind": "human"}, promptSource="typed")


def test_a_sidechain_user_record_in_a_main_file_ends_no_open_call() -> None:
    script = Script()
    script.human()
    script.call("Agent", "toolu_open", subagent_type="general-purpose")
    assert _abandoned(_sidechain_prompt(script)) == []
    assert _abandoned(script.human("the owner types")) == ["toolu_open"]


def test_the_same_user_record_in_an_agent_file_does_count() -> None:
    script = Script(file_key="a1", sidechain=True)
    script.human()
    script.call("Agent", "toolu_nested", subagent_type="general-purpose")
    assert _abandoned(script.human("go on")) == ["toolu_nested"]


def test_the_open_call_bound_forgets_the_oldest_and_ends_the_rest() -> None:
    script = Script()
    script.human()
    for n in range(extract_moved.MAX_OPEN_AGENTS + 1):
        script.call("Agent", f"toolu_{n:04d}", subagent_type="general-purpose")
    ended = _abandoned(script.human("next"))
    assert len(ended) == extract_moved.MAX_OPEN_AGENTS and "toolu_0000" not in ended and "toolu_0001" in ended


def _copied(script: Script, record: Dict[str, Any]) -> List[Any]:
    return script.feed({**record, "forkedFrom": {"sessionId": "c0000000-0000-4000-9000-000000000001", "messageUuid": "u1"}})


def test_a_copied_head_read_as_own_records_still_settles_its_calls() -> None:
    for cold, want in ((True, ["toolu_h"]), (False, [])):
        script = Script()
        script.copied_head = cold
        _copied(script, {"type": "user", "message": {"role": "user", "content": "head prompt"}, "origin": {"kind": "human"}, "promptSource": "typed"})
        _copied(script, {"type": "assistant", "message": {"role": "assistant", "model": "m", "id": "msg_h", "stop_reason": "tool_use",
                                                          "content": [{"type": "tool_use", "id": "toolu_h", "name": "Agent", "input": {}}]}})
        got = _abandoned(_copied(script, {"type": "user", "message": {"role": "user", "content": "head prompt two"}, "origin": {"kind": "human"}, "promptSource": "typed"}))
        assert got == want, cold


def test_an_errored_result_with_a_duration_is_not_a_finished_inline_run() -> None:
    script = Script()
    script.human()
    script.call("Task", "toolu_old", subagent_type="general-purpose")
    events = script.user([{"type": "tool_result", "tool_use_id": "toolu_old", "content": "refused", "is_error": True}],
                         toolUseResult={"content": [{"type": "text", "text": "x"}], "totalDurationMs": 1200, "totalTokens": 5})
    assert [d for d in datas(events, "subagent_end") if d.get("status") == "completed"] == []


def test_a_taskstopped_agent_resumed_by_sendmessage_is_a_real_difference_if_the_timeline_misses_it() -> None:
    from src.core.timeline import shadow_subagents
    from src.core.timeline.reader_shadow import Diff
    from src.core.timeline.shadow_agent_proofs import FIELD_END, OPEN, ended
    from src.core.timeline.shadow_subagents import _explainer

    assert "resumed_after_end" not in shadow_subagents.KNOWN.gaps and "resumed_after_end" not in shadow_subagents.KNOWN.names
    assert _explainer(frozenset())(Diff("a1", FIELD_END, OPEN, ended("stopped"))) is None
