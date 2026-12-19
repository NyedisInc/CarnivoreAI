
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from src.core.timeline import plugin
from src.core.timeline.model import Kind
from tests.python.timeline.t14x_support import Script, datas, of_kind
from tests.python.timeline.test_cold_index import _appended, _db, _record, _write
from tests.python.timeline.test_fold_cases import _same
from tests.python.timeline.fold_fixtures import assistant, at, call, result, user

VIA = "synthetic_no_response"


def _placeholder(parent: str | None = None, text: str = "No response requested.", **fields: Any) -> Dict[str, Any]:
    return {"type": "assistant", "parentUuid": parent, "isApiErrorMessage": False, "message": {
        "id": "00000000-0000-4000-8000-000000000001", "role": "assistant", "model": "<synthetic>", "stop_reason": "stop_sequence",
        "content": [{"type": "text", "text": text}]}, **fields}


def _ends(events: List[Any]) -> List[Dict[str, Any]]:
    return datas(events, Kind.TURN_END.value)


def test_a_placeholder_after_a_prompt_ends_the_turn() -> None:
    script = Script()
    script.feed({"type": "user", "uuid": "p1", "message": {"role": "user", "content": "go"}, "origin": {"kind": "human"},
                 "promptSource": "typed"})
    events = script.feed(_placeholder("p1"))
    assert _ends(events) == [{"via": VIA, "end": "normal"}]
    assert of_kind(events, Kind.NOTICE) and of_kind(events, Kind.TURN_END)[0].turn is not None


def test_a_placeholder_after_a_tool_result_ends_the_turn() -> None:
    script = Script()
    script.human()
    script.call("Bash", "t1")
    script.user([{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}], uuid="r1")
    assert _ends(script.feed(_placeholder("r1"))) == [{"via": VIA, "end": "normal"}]


def test_the_resume_placeholder_ends_no_turn_even_when_an_older_turn_was_left_open() -> None:
    script = Script()
    script.human()
    nudge = script.user("continue", isMeta=True, uuid="n1")
    assert of_kind(nudge, "harness_prompt") and not _ends(nudge)
    assert _ends(script.feed(_placeholder("n1"))) == []


def test_a_placeholder_after_an_ended_turn_adds_no_second_end() -> None:
    script = Script()
    script.human()
    script.user([{"type": "text", "text": "[Request interrupted by user]"}])
    assert _ends(script.feed(_placeholder("x"))) == []


def test_the_index_turn_row_carries_the_new_end_via(tmp_path: Path) -> None:
    lines = [_record("user", 1, message={"role": "user", "content": "go"}, origin={"kind": "human"}, promptSource="typed"),
             _record("assistant", 2, **_placeholder("u0000001-0000-4000-8000-000000000000"))]
    path = tmp_path / "c0000001-0000-4000-9000-000000000000.jsonl"
    conn = _db()
    plugin.TIMELINE.on_events(conn, (_appended(path, _write(path, lines)),))
    assert conn.execute("SELECT end_via, end_kind FROM turns").fetchall() == [(VIA, "normal")]


def test_the_new_end_moves_no_light_or_parity_field(tmp_path: Path) -> None:
    records = [user(1, "go"), assistant(2, [call("t_a", "Bash")]), result(3, "t_a"),
               {**_placeholder(), "timestamp": at(4)}]
    _case, got, legacy = _same(tmp_path, "synthetic_end", records)
    assert legacy.turn_end_kind is None and got.turn_end_kind is None


def _prompted() -> Script:
    script = Script()
    script.feed({"type": "user", "uuid": "p1", "message": {"role": "user", "content": "go"}, "origin": {"kind": "human"},
                 "promptSource": "typed"})
    return script


def test_an_unflagged_api_error_text_ends_the_turn_as_error() -> None:
    events = _prompted().feed(_placeholder("p1", "API Error: fixture detail"))
    assert _ends(events) == [{"via": "stop_reason", "end": "error"}]


def test_an_unflagged_prompt_too_long_text_ends_the_turn_as_error() -> None:
    events = _prompted().feed(_placeholder("p1", "Prompt is too long"))
    assert _ends(events) == [{"via": "stop_reason", "end": "error"}]


def test_an_unflagged_synthetic_with_other_text_ends_nothing() -> None:
    assert _ends(_prompted().feed(_placeholder("p1", "fixture words"))) == []


def test_an_assistant_continuation_after_a_synthetic_end_reopens_the_turn() -> None:
    script = _prompted()
    script.feed(_placeholder("p1"))
    events = script.reply()
    turn = of_kind(events, Kind.REPLY)[0].turn
    assert turn is not None and turn == script.ctx.turn
    assert [e.kind for e in events if e.turn != turn] == []
    assert _ends(events) == [{"via": "stop_reason", "end": "normal", "merged": True}]
