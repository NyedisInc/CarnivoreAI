
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from src.core.timeline.context import ExtractContext
from src.core.timeline.extract import extract_line
from src.core.timeline.facts_adapter import facts_from_state
from src.core.timeline.fold import ConvState, fold_record
from src.core.timeline.model import Kind
from tests.python.timeline import fold_fixtures as fx

TYPED: Dict[str, Any] = {"origin": {"kind": "human"}, "promptSource": "typed"}


def _records() -> List[Dict[str, Any]]:
    stop = fx.result(14, "toolu_stop", message="Successfully stopped task: a1 (fixture)", task_id="a1", task_type="local_agent")
    inline = fx.result(20, "toolu_inline", totalDurationMs=1200, totalTokens=5)
    return [
        fx.user(0, "start", **TYPED),
        fx.assistant(1, [fx.call("toolu_lost", "Agent")], msg="m1"),
        fx.user(2, "next", **TYPED),
        fx.assistant(3, [fx.call("toolu_bg", "Agent")], msg="m2"),
        fx.agent_launch(4, "toolu_bg", "a1"),
        fx.assistant(5, [{"type": "text", "text": "ok"}], msg="m3", stop="end_turn"),
        fx.turn_end(6),
        fx.user(10, "again", **TYPED),
        fx.assistant(11, [fx.call("toolu_stop", "TaskStop")], msg="m4"),
        stop,
        fx.assistant(15, [{"type": "text", "text": "done"}], msg="m5", stop="end_turn"),
        fx.turn_end(16),
        fx.user(17, "old", **TYPED),
        fx.assistant(18, [fx.call("toolu_inline", "Task")], msg="m6"),
        inline,
        fx.assistant(21, [{"type": "text", "text": "fin"}], msg="m7", stop="end_turn"),
        fx.turn_end(22),
    ]


def _fold(lines: List[fx.Line], keep_agent_ends: bool) -> ConvState:
    state, ctx = ConvState(conv=fx.CONV), ExtractContext(conv=fx.CONV)
    for record, raw, end in lines:
        events = extract_line(ctx, raw, end)
        fold_record(state, record, events if keep_agent_ends else [e for e in events if e.kind is not Kind.SUBAGENT_END], end)
    return state


def test_the_fold_is_unmoved_by_the_new_sub_agent_ends(tmp_path: Path) -> None:
    case = fx.build(tmp_path, "v9", _records())
    ctx, emitted = ExtractContext(conv=fx.CONV), []
    for _record, raw, end in case.lines:
        emitted += [(e.data.get("status"), e.data.get("via")) for e in extract_line(ctx, raw, end) if e.kind is Kind.SUBAGENT_END]
    assert ("abandoned", "moved_on") in emitted and ("stopped", "taskstop") in emitted and ("completed", "result") in emitted, emitted
    assert fx.differences(case.fold(), case.legacy(), fx.NO_SKIP) == []
    with_ends, without = _fold(case.lines, True), _fold(case.lines, False)
    now = {"now": fx.NOW, "size": case.size, "tail_bytes": fx.TAIL, "wide_tail_bytes": fx.WIDE, "fresh_history": True}
    assert facts_from_state(with_ends, **now) == facts_from_state(without, **now)
    assert (with_ends.open_turn, sorted(with_ends.launches)) == (without.open_turn, sorted(without.launches))
