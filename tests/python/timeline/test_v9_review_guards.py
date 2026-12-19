
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

import pytest

from src.core.timeline import index_copies as copies
from tests.python.timeline.t14x_support import Script, datas
from tests.python.timeline.test_reader_mismatches_v9 import Recorder, Store
from tests.python.timeline.test_v9_copies_share_only_a_prefix import _common, _ends, _feed, _second_copy, _statuses


def _turn(turn: int, end_off: int, ended_at: Optional[str] = None, via: Optional[str] = None) -> copies._Turn:
    return copies._Turn(turn, turn - 10, end_off, "2026-12-01T10:00:00.000Z", ended_at, via)


def test_a_turn_closed_differently_is_not_the_same_turn() -> None:
    short: Dict[int, copies._Turn] = {1: _turn(100, 150, "2026-12-01T10:05:00.000Z", "turn_duration"), 2: _turn(200, 250)}
    same = {1: _turn(100, 150, "2026-12-01T10:05:00.000Z", "turn_duration"), 2: _turn(200, 300)}
    other_time = {**same, 1: _turn(100, 150, "2026-12-01T10:09:00.000Z", "turn_duration")}
    other_via = {**same, 1: _turn(100, 150, "2026-12-01T10:05:00.000Z", "prompt")}
    assert copies._within(short, same) is True
    assert copies._within(short, other_time) is False and copies._within(short, other_via) is False


def test_a_turn_still_open_in_the_shorter_copy_may_be_closed_in_the_longer() -> None:
    short = {1: _turn(100, 150), 2: _turn(200, 250)}
    long = {1: _turn(100, 150, "2026-12-01T10:05:00.000Z", "turn_duration"), 2: _turn(200, 300)}
    assert copies._within(short, long) is True


def _stale_and_full(tmp_path: Path) -> Store:
    a, b = Recorder(), Recorder()
    for rec in (a, b):
        _common(rec)
        for n in range(5):
            rec.do("human", f"prompt {n}")
    _ends(a)
    store = Store(tmp_path, "/x/a.jsonl")
    _feed(store, a)
    _feed(_second_copy(store, "/x/b.jsonl"), b)
    return store


def test_past_the_turn_cap_the_copies_stay_apart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ok", "capped"):
        (tmp_path / name).mkdir()
    assert _statuses(_stale_and_full(tmp_path / "ok")) == ["completed", "completed"]
    monkeypatch.setattr(copies, "TURN_EVIDENCE_CAP", 3)
    assert _statuses(_stale_and_full(tmp_path / "capped")) == ["completed", "running"]


def test_the_result_of_another_tool_is_not_an_agent_call_answered() -> None:
    script = Script()
    script.human()
    script.call("Bash", "toolu_x", command="true")
    script.result("toolu_x")
    script.call("Agent", "toolu_x", subagent_type="general-purpose")
    ended = datas(script.human("next"), "subagent_end")
    assert [(d["tool_use_id"], d["status"]) for d in ended] == [("toolu_x", "abandoned")]
    early = Script()
    early.human()
    early.result("toolu_y")
    early.call("Agent", "toolu_y", subagent_type="general-purpose")
    assert datas(early.human("next"), "subagent_end") == []
